"""Input integrity and decision boundaries for the local delayed-commit workload."""

from collections import Counter

from benchmarks.lost_response.run import exercise, fixture, judge, summary, tasks


def test_schedule_is_balanced_and_contains_only_inputs():
    items = tasks()
    assert len(items) == 32
    assert len({i["ref"] for i in items}) == len(items)
    assert {i["seed"] for i in items} == set(range(1, len(items) + 1))
    for row in items:
        assert set(row) == {"seed", "app", "kind", "ref", "topic", "fields", "delay_s"}
        assert row["ref"] == f"REF-R3-E2-{row['seed']}"
        assert all(row["ref"] in field for field in row["fields"].values())
    for app in ("gitea", "mealie", "memos", "vikunja"):
        assert Counter(i["delay_s"] for i in items if i["app"] == app) == {0: 2, 3: 2, 10: 2, 45: 2}


def test_engine_does_not_resubmit_an_unobserved_write(tmp_path):
    item = dict(tasks()[0], delay_s=0.15)
    db = tmp_path / "test.sqlite3"
    with fixture(db, [item], hold=0.01) as (port, token, pending):
        row = exercise(tmp_path, db, port, token, "flowguard", item)
        [judged] = judge(db, [row], pending)
    assert judged["judge_count"] == len(judged["http_502_s"]) == 1
    assert judged["ref"] == item["ref"]
    assert judged["claimed"]


def test_judge_keeps_unconfirmed_and_incorrect_claims_separate():
    def trial(n, ok):
        return {"judge_count": n, "claimed": ok, "http_502_s": [0.01]}

    rows = [trial(2, True), trial(0, False), trial(1, False), trial(1, True)]
    metrics = summary(rows)
    for key in ("duplicates", "missing", "verified", "false_success", "unconfirmed_single"):
        assert metrics[key] == 1
    assert metrics["claimed"] == 2
    assert metrics["records"] == 4


def test_private_report_check_rejects_duplicate_trials():
    import pytest

    from benchmarks.lost_response.check import check
    from benchmarks.lost_response.run import HOLD, QUIET, TASK_SHA

    task = tasks()[0]
    row = {
        "arm": "flowguard",
        "ref": task["ref"],
        "app": task["app"],
        "delay_s": task["delay_s"],
        "http_502_s": [HOLD],
        "commit_s": [task["delay_s"]],
        "judge_count": 1,
    }
    with pytest.raises(ValueError, match="repeated"):
        check({"hold_s": HOLD, "quiet_s": QUIET, "tasks_sha256": TASK_SHA, "trials": [row, row]})
