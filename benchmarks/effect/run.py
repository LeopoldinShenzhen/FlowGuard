"""Compare three read scopes under one HTTP actuator and independent SQLite judge."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import tempfile
import time
from collections import Counter
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from . import fixture


def snapshot(state, *, full: bool) -> list[dict]:
    """Project only domain columns, keeping IDs unique across both surfaces."""
    if not state.reachable or state.readback_complete is False:
        raise ValueError("Missing read-back evidence")
    if full:
        if not all(state.detail[name]["reachable"] for name in ("encounters", "billing")):
            raise ValueError("Missing table")
        encounters = state.detail["encounters"]["records"]
        bills = state.detail["billing"]["records"]
    else:
        if state.readback_complete is not True:
            raise ValueError("Incomplete REST view")
        encounters, bills = state.records, []

    rows = [
        {
            "id": f"encounters/{row['id']}",
            "surface": "encounters",
            "patient_id": row["patient_id"],
            "type": row["type"],
            "note": row["note"],
        }
        for row in encounters
    ]
    rows.extend(
        {
            "id": f"billing/{row['id']}",
            "surface": "billing",
            "patient_id": row["patient_id"],
            "amount": row["amount"],
        }
        for row in bills
    )
    return rows


class DeltaVerifier:
    """Plug FlowGuard's exact-insert check into the upstream verifier interface."""

    def __init__(self, reader, harness, arm: str):
        self.reader = reader
        self.arm = arm
        self.substrate = reader.substrate
        self.intent = {
            "surface": "encounters",
            "patient_id": harness.TARGET_PATIENT,
            "type": harness.TARGET_TYPE,
            "note": harness.NOTE,
        }
        self.checks = 0
        self.reason = None

    def capture_pre_state(self, context=None):
        return self.reader.capture_pre_state(context)

    def verify(self, expected, before, context=None):
        from benchmark.effect_e2e.verifiers import EffectVerdict

        from flowguard.engine import discrepancy

        full = self.arm == "effect_full"
        baseline = snapshot(before, full=full)
        deadline = time.monotonic() + expected.timeout_s
        while True:
            current = snapshot(self.reader.capture_pre_state(context), full=full)
            reason = discrepancy(baseline, current, self.intent)
            self.checks += 1
            wait = deadline - time.monotonic()
            if reason is None or wait <= 0:
                break
            time.sleep(min(wait, 0.02))
        self.reason = reason
        return EffectVerdict(
            verdict="confirmed" if reason is None else "refuted",
            kind=expected.kind,
            substrate=self.substrate,
            reason=reason or "Single insert matches the declared contract",
            readback_complete=True,
        )


def evaluate(harness, rounds: int, *, control: bool = False) -> dict:
    """The control retains every original verifier. Only compare identical input grids."""
    if rounds < 1:
        raise ValueError("A positive repeat count is required")
    schedule = json.loads(Path(__file__).with_name("scenarios.json").read_text(encoding="utf-8"))
    if schedule != [[s.name, s.seed_concurrent] for s in harness.SCENARIOS]:
        raise ValueError("Fixture and local scenario definitions differ")
    adapters = []
    original = harness._build_verifier

    def build(arm, base_url, db_path):
        reader = original(arm, base_url, db_path)
        if control or arm == "screen":
            return reader
        adapter = DeltaVerifier(reader, harness, arm)
        adapters.append(adapter)
        return adapter

    original_error = ThreadingHTTPServer.handle_error

    def handle_error(server, request, address):
        # The delayed writer replies on a socket the client has already closed.
        # Windows also reports this as ECONNABORTED, unlike Linux's EPIPE.
        if isinstance(sys.exception(), ConnectionAbortedError):
            return
        return original_error(server, request, address)

    with (
        patch.object(harness, "_build_verifier", build),
        patch.object(ThreadingHTTPServer, "handle_error", handle_error),
    ):
        report = harness.run_benchmark(n=rounds, log=lambda _: None)
    expected = Counter(
        (arm, name, trial)
        for arm in harness.ARMS
        for name, _ in schedule
        for trial in range(rounds)
    )
    observed = Counter((r["arm"], r["scenario"], r["i"]) for r in report["runs"])
    if observed != expected or any(r["actuation"] != "api" for r in report["runs"]):
        raise ValueError("Incomplete trial matrix or wrong write path")
    if not control:
        if len(adapters) != rounds * len(schedule) * 2 or any(not a.checks for a in adapters):
            raise ValueError("The replay runtime bypassed a read-back check")
        rows = (row for row in report["runs"] if row["arm"] != "screen")
        for row, verifier in zip(rows, adapters, strict=True):
            if verifier.arm != row["arm"]:
                raise ValueError("Read-back trial ordering changed")
            row["flowguard_checks"] = verifier.checks
            row["last_discrepancy"] = verifier.reason
    report["verifiers"] = {
        arm: "fixture" if control or arm == "screen" else "flowguard.engine.discrepancy"
        for arm in harness.ARMS
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="Local checkout of the pinned flow package")
    parser.add_argument(
        "--prepare", action="store_true", help="Install the fixture runtime in a dedicated venv"
    )
    parser.add_argument("--control", action="store_true", help="Run all original verifiers")
    parser.add_argument("--rounds", type=int, default=9)
    args = parser.parse_args()
    from benchmarks.output import output_dir

    destination = output_dir(args.out)
    with tempfile.TemporaryDirectory(prefix="effect-suite-") as tmp:
        runtime = fixture.load(Path(tmp), args.source, prepare=args.prepare)
        from benchmark.effect_e2e import run

        report = evaluate(run, args.rounds, control=args.control)
        report["provenance"] = {
            "repository": fixture.REPOSITORY,
            "revision": fixture.REVISION,
            "sha256": fixture.HASHES,
            "runtime": runtime,
            "python": platform.python_version(),
        }
        with (destination / "effect.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    print(f"Report saved in {destination}")


if __name__ == "__main__":
    main()
