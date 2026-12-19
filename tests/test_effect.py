"""Offline tests of read-scope normalization, using only synthetic input rows."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks.effect import fixture
from benchmarks.effect.run import snapshot
from flowguard.engine import discrepancy

VISIT = {"patient_id": "demo", "type": "Visit", "note": "follow up"}
INTENT = {"surface": "encounters", **VISIT}


def full(encounters, bills):
    state = SimpleNamespace(
        reachable=True,
        readback_complete=None,
        detail={
            "encounters": {"reachable": True, "records": encounters},
            "billing": {"reachable": True, "records": bills},
        },
    )
    return snapshot(state, full=True)


def test_sql_view_namespaces_ids_and_catches_collateral_rows():
    visit = {"id": 1, **VISIT}
    bill = {"id": 1, "patient_id": "demo", "amount": "3"}
    assert discrepancy([], full([visit], []), INTENT) is None
    assert discrepancy([], full([visit], [bill]), INTENT) == "extra_inserts"
    assert discrepancy(full([], [bill]), full([visit], [bill]), INTENT) is None
    assert (
        discrepancy(full([], [bill]), full([visit], [dict(bill, amount="5")]), INTENT)
        == "prior_row_changed"
    )


def test_rest_view_requires_coverage():
    visit = {"id": 8, "source": "agent", "key": "transport-ID", **VISIT}
    state = SimpleNamespace(reachable=True, readback_complete=None, records=[visit])
    with pytest.raises(ValueError):
        snapshot(state, full=False)
    state.readback_complete = True
    assert discrepancy([], snapshot(state, full=False), INTENT) is None
    state.reachable = False
    with pytest.raises(ValueError):
        snapshot(state, full=False)


def test_fixture_checks_integrity_before_execution(tmp_path):
    path = tmp_path / "incoming"
    path.mkdir()
    (path / "LICENSE").write_text("modified", encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        fixture.load(tmp_path / "out", path, prepare=False)


def test_schedule_is_input_only():
    schedule = json.loads(
        Path(fixture.__file__).with_name("scenarios.json").read_text(encoding="utf-8")
    )
    assert len(schedule) == len({name for name, _ in schedule})
    assert all(isinstance(name, str) and isinstance(seed, bool) for name, seed in schedule)
