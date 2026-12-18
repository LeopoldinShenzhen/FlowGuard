"""Run with FLOWGUARD_BROWSER_TESTS=1 and a local Chromium installation."""

import os

import pytest

from flowguard.browser import LocatorError
from flowguard.compiler import ParameterBinder
from flowguard.demo import demo_session
from flowguard.engine import Engine, Workflow

pytestmark = pytest.mark.skipif(
    os.environ.get("FLOWGUARD_BROWSER_TESTS") != "1",
    reason="Browser integration disabled",
)

PARAMS = {
    "operation_id": "invoice-34",
    "target": "E&27",
    "amount": "187.30",
    "memo": "高铁 <14:00> & taxi",
}


def bound(steps):
    return [ParameterBinder.substitute_mapping(step, PARAMS) for step in steps]


def test_heal_then_commit_once(tmp_path):
    with demo_session(tmp_path, drift=True) as (browser, template, read):
        original = bound(template)
        fixed = browser.prepare(original)
        assert browser.repairs == 1
        assert fixed[4]["selector"] == "#cost-v2"
        assert original[4]["selector"] == "#amount"
        assert read() == []
        assert browser.identity() == PARAMS["target"]
        browser.submit()
        with pytest.raises(RuntimeError):
            browser.submit()
        assert read() == [dict(PARAMS, id="1")]
        assert browser.prepare(fixed) == fixed
        assert browser.repairs == 0


def test_lost_response_preserves_committed_row(tmp_path):
    with demo_session(tmp_path, fault="lost") as (browser, template, read):
        browser.prepare(bound(template))
        assert browser.identity() == PARAMS["target"]
        with pytest.raises(RuntimeError, match="acknowledgement"):
            browser.submit()
        assert read() == [dict(PARAMS, id="1")]


@pytest.mark.parametrize(
    ("fault", "status", "reason"),
    [
        ("lost", "verified", None),
        ("missing", "pending", "no_insert"),
        ("wrong_target", "pending", "field_mismatch"),
        ("wrong_amount", "pending", "field_mismatch"),
        ("duplicate", "pending", "extra_inserts"),
        ("extra", "pending", "extra_inserts"),
    ],
)
def test_verified_replay_with_browser_faults(tmp_path, fault, status, reason):
    with demo_session(tmp_path, drift=True, fault=fault) as (browser, template, read):
        engine = Engine(tmp_path, checks=1)
        workflow = Workflow("expense", "test", template)
        result = engine.run(workflow, PARAMS, browser, read, authorize=lambda _: True)
        assert result["status"] == status
        assert result.get("reason") == reason
        assert result["repairs"] == 1
        assert bool(list((tmp_path / "plans").glob("*.json"))) == (status == "verified")
        snapshot = read()
        # Reopen the ledger and reconcile. A new request for the same operation
        # must never dispatch a second write, including after an empty read.
        recovered = Engine(tmp_path, checks=1).run(workflow, PARAMS, browser, read)
        assert recovered["status"] == status
        assert read() == snapshot


def test_ambiguous_control_changed_identity_and_budget(tmp_path):
    with demo_session(tmp_path, drift=True) as (browser, template, read):
        steps = bound(template)
        browser.max_repairs = 0
        with pytest.raises(LocatorError, match="budget"):
            browser.prepare(steps)
        browser.max_repairs = 1
        browser.page.evaluate(
            """() => document.body.insertAdjacentHTML('beforeend',
                '<input id="decoy" aria-label="Amount" hidden>')"""
        )
        with pytest.raises(LocatorError, match="Ambiguous"):
            browser.prepare(steps[4:])
        browser.prepare(steps)
        assert browser.identity() == PARAMS["target"]
        browser.page.locator("[data-identity]").evaluate("el => el.textContent = 'changed'")
        with pytest.raises(RuntimeError, match="identity"):
            browser.submit()
        with pytest.raises(ValueError, match="origin"):
            browser.prepare([{"op": "goto", "value": "//example.org/"}, steps[-1]])
        assert read() == []
