import json
from unittest.mock import MagicMock, Mock

import pytest
from cryptography.exceptions import InvalidSignature

from flowguard import Engine, Workflow
from flowguard.engine import discrepancy
from flowguard.ledger import Conflict
from flowguard.planner import ChatPlanner
from flowguard.service import expense_spec
from flowguard.signing import approved_by, issue_approval, keypair, verify

REQUEST = {
    "target": "customer-123",
    "amount": "102.75",
    "operation_id": "sample-a",
    "memo": "private note",
}


class Desk:
    def __init__(self):
        self.rows = []
        self.submits = 0
        self.repair = None
        self.drop = False

    def prepare(self, steps):
        if self.repair:
            steps[4]["selector"] = self.repair
        self.steps = steps
        return steps

    def identity(self):
        return self.steps[1]["value"]

    def submit(self):
        self.submits += 1
        if self.drop:
            raise TimeoutError
        self.rows.append(
            dict(
                id=str(self.submits),
                target=self.identity(),
                amount=self.steps[4]["value"],
                memo=self.steps[5]["value"],
                operation_id=self.steps[6]["value"],
            )
        )

    def read(self):
        return self.rows


def test_compile_repair_and_resume(tmp_path):
    engine = Engine(tmp_path, checks=1)
    spec = expense_spec()
    desk = Desk()
    planner = Mock(return_value="default")

    def call(operation):
        return engine.run(
            spec,
            dict(REQUEST, operation_id=operation),
            desk,
            desk.read,
            authorize=lambda _: True,
            planner=planner,
        )

    first = call("sample-a")
    assert first["mode"] == "cold"
    path = next((tmp_path / "plans").glob("*.json"))
    assert not any(v in path.read_text() for v in REQUEST.values())
    assert call("sample-b")["mode"] == "warm"
    assert desk.steps[6]["value"] == "sample-b"
    assert call("sample-a")["receipt"] == first["receipt"]
    original = path.read_bytes()
    desk.repair = "#changed"
    desk.drop = True
    assert call("sample-c")["status"] == "pending"
    assert path.read_bytes() == original
    assert call("sample-c")["status"] == "pending"
    assert desk.submits == 3
    desk.drop = False
    assert call("sample-d")["mode"] == "healed"
    desk.repair = None
    assert call("sample-e")["mode"] == "warm"
    assert desk.steps[4]["selector"] == "#changed"
    planner.assert_called_once()
    document = json.loads(path.read_text())
    document["steps"][-1]["selector"] = "#forged"
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="integrity"):
        call("sample-f")
    assert desk.submits == 5


def test_delayed_commit_after_restart_no_dispatch_or_plan(tmp_path):
    desk = Desk()
    desk.drop = True
    result = Engine(tmp_path, checks=1).run(
        expense_spec(), REQUEST, desk, desk.read, authorize=lambda _: True
    )
    assert result["reason"] == "no_insert"
    desk.rows.append(dict(REQUEST, id="5"))
    result = Engine(tmp_path).run(expense_spec(), REQUEST, desk, desk.read)
    assert result["status"] == "verified" and result["mode"] == "reconciled"
    assert not (tmp_path / "plans").exists() and desk.submits == 1
    with pytest.raises(Conflict):
        Engine(tmp_path).run(expense_spec(), dict(REQUEST, amount="500"), desk, desk.read)


def test_wrong_identity_or_expired_approval_cannot_arm(tmp_path, monkeypatch):
    engine = Engine(tmp_path)
    desk = Desk()
    key = keypair(tmp_path / "approver.key")
    spec = expense_spec()
    token = issue_approval(key, spec.fingerprint(REQUEST))
    check = approved_by(key.public_key(), token)
    for auth in (None, lambda _: 1, check):
        with pytest.raises(PermissionError):
            engine.run(spec, dict(REQUEST, amount="600"), desk, desk.read, authorize=auth)
    assert engine.ledger.status("sample-a") is None
    desk.identity = lambda: "customer-other"
    with pytest.raises(PermissionError, match="identity"):
        engine.run(spec, REQUEST, desk, desk.read, authorize=check)
    assert engine.ledger.status("sample-a")["state"] == "ready"
    monkeypatch.setattr("flowguard.signing.time.time", lambda: token["body"]["expires"] + 1)
    with pytest.raises(PermissionError):
        engine.run(spec, REQUEST, desk, desk.read, authorize=check)
    assert desk.submits == 0


def test_bad_receipt_and_reused_approval(tmp_path):
    engine = Engine(tmp_path)
    desk = Desk()
    proof = engine.run(expense_spec(), REQUEST, desk, desk.read, authorize=lambda _: True)[
        "receipt"
    ]
    assert verify(engine.key.public_key(), "receipt", proof)[
        "request"
    ] == expense_spec().fingerprint(REQUEST)
    assert REQUEST["memo"] not in json.dumps(proof)
    with pytest.raises(ValueError):
        verify(engine.key.public_key(), "approval", proof)
    proof["body"]["request"] = "replacement"
    with pytest.raises(InvalidSignature):
        verify(engine.key.public_key(), "receipt", proof)


def test_old_rows_and_duplicate_row_ids():
    old = dict(REQUEST, id="1", operation_id="old")
    new = dict(REQUEST, id="2")
    assert discrepancy([old], [new, old], REQUEST) is None
    assert discrepancy([old], [new, dict(old, memo="changed")], REQUEST) == "prior_row_changed"
    assert discrepancy([old], [new], REQUEST) == "prior_row_changed"
    with pytest.raises(ValueError):
        discrepancy([old], [old, new, new], REQUEST)


def test_preexisting_reference_and_untrusted_step(tmp_path):
    engine = Engine(tmp_path)
    desk = Desk()
    desk.rows.append(dict(REQUEST, id="42"))
    with pytest.raises(Conflict):
        engine.run(expense_spec(), REQUEST, desk, desk.read, authorize=lambda _: True)
    assert not desk.submits
    spec = expense_spec()
    spec.steps[1]["selector"] = "#{{target}}"
    with pytest.raises(ValueError, match="Only form values"):
        engine.run(
            spec, dict(REQUEST, operation_id="next"), desk, desk.read, authorize=lambda _: True
        )


def test_cold_chat_route_sees_only_labels(monkeypatch, tmp_path):
    engine = Engine(tmp_path)
    example = expense_spec()
    alt = expense_spec().steps
    alt[1]["selector"] = "#alternate"
    spec = Workflow(example.name, example.scope, example.steps, {"alternate": alt})
    desk = Desk()
    reply = {"choices": [{"message": {"content": json.dumps({"route": "alternate"})}}]}
    http = MagicMock()
    http.return_value.__enter__.return_value.read.return_value = json.dumps(reply).encode()
    monkeypatch.setattr("urllib.request.urlopen", http)
    planner = ChatPlanner("https://model.example/v1/chat/completions", "model")
    for i in (1, 2):
        result = engine.run(
            spec,
            dict(REQUEST, operation_id=str(i)),
            desk,
            desk.read,
            authorize=lambda _: True,
            planner=planner,
        )
        assert result["planner_calls"] == 2 - i and desk.steps[1]["selector"] == "#alternate"
    http.assert_called_once()
    request = http.call_args.args[0].data.decode()
    assert all(v not in request for v in [*REQUEST.values(), "#alternate"])


def test_pending_restart_checks_hashed_baseline(tmp_path):
    engine = Engine(tmp_path, checks=1)
    desk = Desk()
    desk.drop = True
    old = dict(REQUEST, id="prior", memo="private contents", operation_id="prior-op")
    desk.rows.append(old)
    result = engine.run(expense_spec(), REQUEST, desk, desk.read, authorize=lambda _: True)
    assert result["status"] == "pending"
    for file in tmp_path.glob("operations.sqlite3*"):
        assert b"private contents" not in file.read_bytes()
    desk.rows.append(dict(REQUEST, id="new"))
    old["memo"] = "changed"
    recovered = Engine(tmp_path).run(expense_spec(), REQUEST, desk, desk.read)
    assert recovered["reason"] == "prior_row_changed"
    old["memo"] = "private contents"
    assert Engine(tmp_path).run(expense_spec(), REQUEST, desk, desk.read)["status"] == "verified"
    assert desk.submits == 1


def test_upgrade_recovers_old_plain_row_snapshots(tmp_path):
    engine = Engine(tmp_path)
    spec = expense_spec()
    desk = Desk()
    old = dict(REQUEST, id="old", operation_id="old")
    claim = engine.ledger.claim(REQUEST["operation_id"], spec.fingerprint(REQUEST))
    engine.ledger.arm(claim, [old])
    engine.ledger.release(claim)
    desk.rows = [dict(REQUEST, id="new"), old]
    assert Engine(tmp_path).run(spec, REQUEST, desk, desk.read)["status"] == "verified"
    assert desk.submits == 0


def test_reject_early_commit_and_malformed_binding(tmp_path):
    for i in range(2):
        spec = expense_spec()
        if i == 0:
            spec.steps.insert(1, dict(spec.steps[-1], op="click"))
        else:
            spec.steps[1]["value"] += "{{invalid field}}"
        desk = Desk()
        with pytest.raises(ValueError):
            Engine(tmp_path / str(i)).run(spec, REQUEST, desk, desk.read, authorize=lambda _: True)
        assert not hasattr(desk, "steps")


def test_approval_rechecked_at_write_boundary(tmp_path):
    desk = Desk()
    permit = Mock(side_effect=[True, False])
    with pytest.raises(PermissionError, match="expired"):
        Engine(tmp_path).run(expense_spec(), REQUEST, desk, desk.read, authorize=permit)
    assert desk.submits == 0
    assert Engine(tmp_path).ledger.status(REQUEST["operation_id"])["state"] == "ready"
