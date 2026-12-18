"""Re-score historical trials locally. No agent, model, or write is executed."""

import argparse
import csv
import hashlib
import io
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
EXPECTED = {
    "openemr.csv": "cc8c78705709d0a4638ec9974962f59a08d93a127bce7fc90249945d912a2d01",
    "faults.csv": "37d4fc8fbe2965c4cd77b8047a47d9e5b662f17dc54513a79dffe751bbe1c578",
    "lost_response.csv": "47dadd6493b6a0539ae27d1a1be34aef7d622f5b06fdcfb736abc10d8087eebd",
}


def rows_by_arm(filename: str) -> dict[str, list[dict]]:
    # read_text normalizes Windows CRLF to LF before comparison.
    text = (HERE / filename).read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != EXPECTED[filename]:
        raise ValueError(f"Reference data changed: {filename}")
    groups = {}
    for row in csv.DictReader(io.StringIO(text)):
        groups.setdefault(row["arm"], []).append(row)
    return groups


def score() -> dict:
    emr = {}
    for arm, rows in rows_by_arm("openemr.csv").items():
        emr[arm] = {
            "runs": len(rows),
            "successes": sum(int(r["success"]) for r in rows),
            "p50_seconds": median(float(r["wall_s"]) for r in rows),
            "total_api_calls": sum(int(r["api_calls"]) for r in rows),
        }
    agent = emr["agent"]["p50_seconds"]
    replay = emr["compiled"]["p50_seconds"]
    emr["reduction_pct_raw"] = round(100 * (1 - replay / agent), 1)
    emr["reduction_pct_displayed"] = round(100 * (1 - round(replay, 1) / round(agent, 1)), 1)

    faults = {}
    for arm, rows in rows_by_arm("faults.csv").items():
        wrong = [r for r in rows if not int(r["gt_correct"])]
        missed = sum(int(r["reported_success"]) for r in wrong)
        faults[arm] = {
            "trials": len(rows),
            "wrong": len(wrong),
            "missed": missed,
            "missed_pct_of_wrong": 100 * missed / len(wrong),
            "missed_pct_of_all": 100 * missed / len(rows),
        }

    lost = {}
    for arm, rows in rows_by_arm("lost_response.csv").items():
        duplicates = sum(int(r["judge_count"]) > 1 for r in rows)
        lost[arm] = {
            "tasks": len(rows),
            "requests": sum(int(r["save_requests_sent"]) for r in rows),
            "with_duplicates": duplicates,
            "duplicate_pct": 100 * duplicates / len(rows),
            "verified": sum(
                int(r["judge_count"]) == 1 and int(r["system_claimed_done"]) for r in rows
            ),
        }
    return {"openemr": emr, "faults": faults, "lost_response": lost}


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify-source",
        action="store_true",
        help="Check extracts against pinned public GitHub data",
    )
    args = parser.parse_args()
    if args.verify_source:
        from extract import extracts

        for name, data in extracts():
            if data != (HERE / name).read_text(encoding="utf-8"):
                raise ValueError(f"Projection differs from public data: {name}")
    print(json.dumps({"source": "historical reference", **score()}, indent=2))
