"""Single-write, verified replay. Only the terminal action may change business state."""

from __future__ import annotations

import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from .compiler import _SAFE_NAME_RE, _TEMPLATE_VAR_RE, CompiledPlan, ParameterBinder
from .ledger import Conflict, Ledger
from .signing import digest, keypair, publish, sign, verify

Rows = list[dict[str, str]]
Steps = list[dict[str, str]]


class Driver(Protocol):
    def prepare(self, steps: Steps) -> Steps: ...
    def identity(self) -> str: ...
    def submit(self) -> None: ...


@dataclass(frozen=True)
class Workflow:
    """All routes must implement the same insert and have a single submit."""

    name: str
    scope: str
    steps: Steps
    alternatives: dict[str, Steps] = field(default_factory=dict)

    @property
    def source(self) -> str:
        return digest(asdict(self))

    def fingerprint(self, params: dict[str, str]) -> str:
        return digest({"workflow": self.source, "params": params})

    def routes(self) -> dict[str, Steps]:
        if (
            not _SAFE_NAME_RE.fullmatch(self.name)
            or not self.scope.strip()
            or "default" in self.alternatives
        ):
            raise ValueError("Invalid workflow name, scope or route")
        return {"default": self.steps, **self.alternatives}


def _bind(steps: Steps, params: dict[str, str]) -> Steps:
    if not steps or steps[-1]["op"] != "submit":
        raise ValueError("Missing terminal submit")
    result, variables = [], set()
    terminal = steps[-1].get("selector")
    for index, step in enumerate(steps):
        op = step["op"]
        if op not in {"goto", "click", "submit", "fill", "select"} or (
            op == "submit" and index < len(steps) - 1
        ):
            raise ValueError("Invalid action or multiple submissions")
        if op == "click" and step.get("selector") == terminal:
            raise ValueError("The submit selector cannot be used in the preparation phase")
        if op in {"fill", "select", "goto"} and not isinstance(step.get("value"), str):
            raise ValueError("Missing action value")
        if set(step) - {"op", "value", "selector", "label"}:
            raise ValueError("Unexpected step attributes")
        if op != "goto" and not step.get("selector"):
            raise ValueError("Expected a selector")
        for key, text in step.items():
            if not isinstance(text, str) or (
                "{{" in text and not (key == "value" and op in ("fill", "select"))
            ):
                raise ValueError("Only form values may contain variables")
        bound = dict(step)
        if op in {"fill", "select"}:
            literal = _TEMPLATE_VAR_RE.sub("", step["value"])
            if "{{" in literal or "}}" in literal:
                raise ValueError("Malformed form value placeholder")
            variables.update(_TEMPLATE_VAR_RE.findall(step["value"]))
            bound["value"] = ParameterBinder.substitute(step["value"], params)
        result.append(bound)
    if variables != set(params):
        raise ValueError("Workflow variables must match the business fields")
    return result


def _candidate(template: Steps, bound: Steps, actual: Steps) -> Steps:
    result = deepcopy(template)
    for base, before, after in zip(result, bound, actual, strict=True):
        if before == after:
            continue
        selector = after.get("selector")
        if (
            not before.get("label")
            or not isinstance(selector, str)
            or not selector
            or after != {**before, "selector": selector}
        ):
            raise ValueError("Only a labeled step's selector can be repaired")
        base["selector"] = selector
    return result


def _index(rows: Rows) -> dict[str, dict]:
    entries = {row["id"]: row for row in rows}
    if len(entries) != len(rows) or not all(isinstance(k, str) and k for k in entries):
        raise ValueError("Read-back requires unique, non-empty string row IDs")
    return entries


def discrepancy(before: Rows, after: Rows, expected: dict[str, str]) -> str | None:
    """The entire supplied view must be unchanged except for one exact insert."""
    return _compare(_snapshot(before), after, expected)


def _snapshot(rows: Rows) -> dict[str, str]:
    """Persist row hashes so that a pending request does not retain a raw business table."""
    return {digest(k): digest(row) for k, row in _index(rows).items()}


def _compare(old: dict[str, str], after: Rows, expected: dict[str, str]) -> str | None:
    new = {digest(k): row for k, row in _index(after).items()}
    if any(k not in new or digest(new[k]) != v for k, v in old.items()):
        return "prior_row_changed"
    added = new.keys() - old.keys()
    if len(added) != 1:
        return "no_insert" if not added else "extra_inserts"
    row = new[next(iter(added))]
    if row != {**expected, "id": row["id"]}:
        return "field_mismatch"
    return None


class Engine:
    def __init__(
        self, directory: str | Path, *, checks: int = 3, interval: float = 0.1, ttl: float = 60
    ):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.ledger = Ledger(self.directory / "operations.sqlite3")
        self.key = keypair(self.directory / "receipt.key")
        publish(self.key, self.directory / "receipt.pub")
        if checks < 1 or interval < 0:
            raise ValueError("Invalid reconciliation bounds")
        self.checks, self.interval, self.ttl = checks, interval, ttl

    def run(
        self,
        workflow: Workflow,
        params: dict[str, str],
        driver: Driver,
        read_rows: Callable[[], Rows],
        *,
        authorize: Callable[[str], bool] | None = None,
        planner=None,
    ) -> dict:
        workflow = deepcopy(workflow)
        params = dict(params)
        if not {"operation_id", "target"} <= params.keys() or "id" in params:
            raise ValueError("Require operation_id and target. id is reserved")
        if ParameterBinder.validate_params(params) != params:
            raise ValueError("Use string keys and values")
        routes = workflow.routes()
        fingerprint = workflow.fingerprint(params)
        # An unapproved request must not reserve a fresh operation identifier.
        existing = self.ledger.status(params["operation_id"])
        if (existing is None or existing["state"] == "ready") and (
            authorize is None or authorize(fingerprint) is not True
        ):
            raise PermissionError("An independent approval is required")
        claim = self.ledger.claim(params["operation_id"], fingerprint, self.ttl)
        if claim.state == "verified":
            body = verify(self.key.public_key(), "receipt", claim.receipt)
            if body["request"] != fingerprint:
                raise Conflict("Receipt does not match request")
            return {
                "status": "verified",
                "mode": "deduplicated",
                "planner_calls": 0,
                "receipt": claim.receipt,
            }

        calls, repairs, mode = 0, 0, "reconciled"
        plan = None
        path = self.directory / "plans" / (workflow.source + ".json")
        try:
            if claim.state == "ready":
                if path.exists():
                    prior = CompiledPlan.load(path)
                    proof = verify(self.key.public_key(), "plan", prior.seal)
                    if (
                        prior.name != workflow.name
                        or prior.source != workflow.source
                        or proof != {"source": workflow.source, "program": digest(prior.steps)}
                    ):
                        raise ValueError("Plan integrity check failed")
                    steps, mode = prior.steps, "warm"
                else:
                    mode, route = "cold", "default"
                    if planner is not None:
                        menu = {
                            key: [step.get("label", step["op"]) for step in trace]
                            for key, trace in routes.items()
                        }
                        calls = 1
                        route = planner(workflow.name, menu)
                    steps = routes[route]
                bound = _bind(steps, params)
                actual = driver.prepare(deepcopy(bound))
                candidate = _candidate(steps, bound, actual)
                repairs = sum(a != b for a, b in zip(candidate, steps, strict=True))
                if repairs:
                    mode = "healed"
                _bind(candidate, params)
                seal = sign(
                    self.key, "plan", {"source": workflow.source, "program": digest(candidate)}
                )
                plan = CompiledPlan(workflow.name, workflow.source, candidate, seal)
                ParameterBinder.assert_no_secrets_leaked(plan.to_json(), params)
                before = deepcopy(read_rows())
                baseline = _snapshot(before)
                before_digest = digest(before)
                if any(row["operation_id"] == claim.operation_id for row in before):
                    raise Conflict("Operation already present without a matching receipt")
                if driver.identity() != params["target"]:
                    raise PermissionError("Target identity mismatch")
                if authorize is None or authorize(fingerprint) is not True:
                    raise PermissionError("Approval expired before dispatch")
                self.ledger.arm(claim, [{"rows_v1": baseline, "digest": before_digest}])
                try:
                    driver.submit()
                except Exception:
                    # The application may have committed. Never retry a dispatch.
                    mode = "reconciled"
            else:
                before = claim.before
                if before is None:
                    raise ValueError("Missing pre-write snapshot")
                if len(before) == 1 and set(before[0]) == {"rows_v1", "digest"}:
                    baseline = before[0]["rows_v1"]
                    before_digest = before[0]["digest"]
                else:
                    # Recover operations created by releases that stored the original rows.
                    baseline = _snapshot(before)
                    before_digest = digest(before)

            for attempt in range(self.checks):
                if attempt:
                    time.sleep(self.interval)
                try:
                    after = deepcopy(read_rows())
                    reason = _compare(baseline, after, params)
                except Exception:
                    reason = "readback_unavailable"
                if reason not in {"no_insert", "readback_unavailable"}:
                    break

            summary = {
                "mode": mode,
                "planner_calls": calls,
                "repairs": repairs,
                "checks": attempt + 1,
            }
            if reason is not None:
                return {**summary, "status": "pending", "reason": reason}

            receipt = sign(
                self.key,
                "receipt",
                {
                    "workflow": workflow.name,
                    "source": workflow.source,
                    "request": fingerprint,
                    "before": before_digest,
                    "after": digest(after),
                    "verified_at_ns": time.time_ns(),
                    "program": digest(plan.steps) if plan else None,
                    **summary,
                },
            )
            self.ledger.finish(claim, receipt)
            result = {**summary, "status": "verified", "receipt": receipt}
            if plan is not None and mode != "warm":
                try:
                    plan.save(path, params_to_audit=params)
                except OSError:
                    result["warning"] = "verified_but_cache_unavailable"
            return result
        finally:
            self.ledger.release(claim)
