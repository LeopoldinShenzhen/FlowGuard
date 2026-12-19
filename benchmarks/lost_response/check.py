"""Recompute aggregate counts and validate the pairing in a private E2 report."""

import argparse
import json
from pathlib import Path

from .run import ARMS, HOLD, QUIET, TASK_SHA, summary, tasks


def check(report):
    if (report["hold_s"], report["quiet_s"], report["tasks_sha256"]) != (HOLD, QUIET, TASK_SHA):
        raise ValueError("Unexpected protocol or schedule")
    expected = {(arm, t["ref"]): (t["app"], t["delay_s"]) for t in tasks() for arm in ARMS}
    for row in report["trials"]:
        key = (row["arm"], row["ref"])
        if expected.pop(key, None) != (row["app"], row["delay_s"]):
            raise ValueError(f"Unknown, repeated or mismatched trial {key}")
        delays = row["commit_s"]
        acks = row["http_502_s"]
        if not delays or len(delays) != len(acks) or len(delays) != row["judge_count"]:
            raise ValueError(f"Unaccounted save at {key}")
        # Millisecond rounding may lower the recorded interval by 0.5 ms.
        if min(acks) < HOLD - 0.001 or min(delays) < row["delay_s"] - 0.001:
            raise ValueError(f"Early response or commit at {key}")
    if expected:
        raise ValueError("Missing paired trials")
    for arm in ARMS:
        rows = [r for r in report["trials"] if r["arm"] == arm]
        totals = report["arms"][arm]
        if totals["all"] != summary(rows):
            raise ValueError(f"Inconsistent aggregate for {arm}")
        by_delay = {
            str(s): summary([r for r in rows if r["delay_s"] == s])
            for s in {r["delay_s"] for r in rows}
        }
        if totals["by_delay_s"] != by_delay:
            raise ValueError(f"Inconsistent delay buckets for {arm}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    check(json.loads(parser.parse_args().report.read_text(encoding="utf-8")))
