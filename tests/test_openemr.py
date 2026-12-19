"""Offline contract tests. No live service, model, or historical outcome files."""

import csv
import hashlib
import os
import statistics
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks.openemr import upstream
from benchmarks.openemr.fixture import PATIENT, Desk, workflow
from benchmarks.openemr.run import assess
from flowguard import Engine
from flowguard.browser import browser_page


def test_openemr_manifest_has_only_distinct_workload_inputs():
    path = Path(upstream.__file__).with_name("tasks.csv")
    with path.open(encoding="utf8") as source:
        records = list(csv.DictReader(source))
    assert set(records[0]) == {"arm", "index", "note_sha256"}
    assert [(r["arm"], int(r["index"])) for r in records] == upstream.trials()
    fingerprints = {bytes.fromhex(row["note_sha256"]) for row in records}
    assert len(fingerprints) == len(records)
    assert all(len(x) == hashlib.sha256().digest_size for x in fingerprints)


def test_openemr_integrity_before_import(tmp_path):
    (tmp_path / "tasks").write_bytes(b"unexpected data")
    with pytest.raises(ValueError, match="digest"):
        upstream.source("tasks", tmp_path)
    with pytest.raises(ValueError, match="outside"):
        upstream.workload(Path(upstream.__file__).parent)


def observations():
    return [
        {"arm": a, "index": i, "wall_s": 1 + i, "planner_calls": int(a == "agent")}
        for a, i in upstream.trials()
    ]


def test_external_ocr_replaces_claim_and_keeps_failures_in_latency(tmp_path):
    rows = observations()
    expected = {}
    for row in rows:
        row["verified"] = True
        row["ocr_success"] = True
        key = row["arm"], row["index"]
        expected[key] = str(key)
        (tmp_path / f"{key[0]}_{key[1]:03d}.png").write_bytes(str(key).encode())

    def judge(data, note):
        assert data.decode() == note
        return SimpleNamespace(success=note != expected["compiled", 19], longest_run=0)

    def percentile(values, p):
        return statistics.quantiles(values, n=100, method="inclusive")[int(p) - 1]

    values = assess(rows, tmp_path, expected, percentile, judge, external=True)
    assert values["compiled"]["saved_row_ocr"] == 19
    assert values["compiled"]["executor_reported_verified"] == 20
    assert "database_confirmed" not in values["compiled"]
    local = assess(rows, tmp_path, expected, percentile)
    assert local["compiled"]["database_confirmed"] == 20
    assert "executor_reported_verified" not in local["compiled"]
    assert values["compiled"]["p50_s"] == 10.5
    assert values["agent"]["planner_calls"] == 10


def test_reject_partial_duplicate_invalid_measurements(tmp_path):
    rows = observations()
    for bad in (
        rows[:-1],
        rows + [rows[0]],
        [*rows[:-1], dict(rows[-1], wall_s=float("nan"))],
        [*rows[:-1], dict(rows[-1], planner_calls=-1)],
    ):
        with pytest.raises(ValueError):
            assess(bad, tmp_path, {}, lambda *_: 0)


@pytest.mark.skipif(os.getenv("FLOWGUARD_BROWSER_TESTS") != "1", reason="Requires a browser")
def test_local_message_fixture_replays_without_planning(tmp_path):
    desk = Desk(tmp_path / "messages.sqlite3")
    engine = Engine(tmp_path / "runtime")
    calls = []

    def select(task, routes):
        assert set(routes) == {"default", "alternate"}
        calls.append(task)
        return "alternate"

    with browser_page() as page:
        driver = desk.attach(page)
        for index in range(2):
            request = {
                "target": PATIENT,
                "note": f"synthetic example {index}",
                "operation_id": str(index),
            }
            trial = engine.run(
                workflow(), request, driver, desk.read, authorize=lambda _: True, planner=select
            )
            assert trial["status"] == "verified"
            assert page.locator("td").first.inner_text() == request["note"]
    assert calls == ["add_patient_message"]
    assert len(desk.read()) == 2
