"""Run the local surrogate or re-score external message screenshots."""

import argparse
import json
import math
import os
import platform
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from benchmarks.output import output_dir
from flowguard import Engine
from flowguard.browser import browser_page

from .fixture import PATIENT, Desk, workflow
from .upstream import COMMIT, screenshot_judge, trials, workload


def measure(out, notes, planner):
    """Time execution only, using a new browser and unique note per attempt."""
    rows = []
    spec = workflow()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        desk = Desk(root / "records.sqlite3")
        replay = Engine(root / "plans")
        with browser_page() as page:
            prepare = {
                "target": PATIENT,
                "operation_id": "setup",
                "note": "Synthetic fixture warmup.",
            }
            warm = replay.run(spec, prepare, desk.attach(page), desk.read, authorize=lambda _: True)
            if warm["status"] != "verified":
                raise RuntimeError("Warmup failed")
        for arm, index in trials():
            if arm == "agent" and not planner:
                continue
            executor = replay if arm == "compiled" else Engine(root / f"cold{index}")
            job = f"{arm}_{index:03d}"
            params = {"target": PATIENT, "operation_id": job, "note": notes[arm, index]}
            decisions = []

            def choose(task, routes):
                decisions.append(None)
                decisions[-1] = planner(task, routes)
                return decisions[-1]

            row = {
                "arm": arm,
                "index": index,
                "role": "replay" if arm == "compiled" else "cold_route",
            }
            with browser_page() as page:
                driver = desk.attach(page)
                row["browser"] = page.context.browser.version
                start = perf_counter()
                try:
                    result = executor.run(
                        spec,
                        params,
                        driver,
                        desk.read,
                        authorize=lambda _: True,
                        planner=choose if planner else None,
                    )
                    row["verified"] = result["status"] == "verified"
                    row["mode"] = result["mode"]
                except Exception as exc:
                    row.update(verified=False, error=type(exc).__name__)
                row["wall_s"] = perf_counter() - start
                row["planner_calls"] = len(decisions)
                row["route_choice"] = decisions
                page.screenshot(path=out / (job + ".png"))
            rows.append(row)
            with (out / "rows.jsonl").open("a", encoding="utf8") as file:
                file.write(json.dumps(row) + "\n")
    return rows


def assess(rows, root, notes, percentile, judge=None, *, external=False):
    """Check completeness before aggregating. The two scores are kept separate."""
    keys = [(r["arm"], r["index"]) for r in rows]
    expected = [
        key for key in trials() if key[0] == "compiled" or any(k[0] == "agent" for k in keys)
    ]
    if len(keys) != len(set(keys)) or set(keys) != set(expected):
        raise ValueError("Expected every compiled trial and, if supplied, every agent trial once")
    arms = {}
    for row, (arm, index) in zip(rows, keys, strict=True):
        wall = row["wall_s"]
        calls = row["planner_calls"]
        if (
            type(index) is not int
            or type(wall) not in (int, float)
            or not math.isfinite(wall)
            or wall < 0
        ):
            raise ValueError("Invalid wall time or task index")
        if type(calls) is not int or calls < 0:
            raise ValueError("Invalid planner calls")
        if judge:
            screen = root / f"{arm}_{index:03d}.png"
            verdict = judge(screen.read_bytes(), notes[arm, index])
            row["ocr_success"] = verdict.success
            row["longest_run"] = verdict.longest_run
        arms.setdefault(arm, []).append(row)
    summary = {}
    for arm, sample in arms.items():
        times = [r["wall_s"] for r in sample]
        stats = {
            "runs": len(sample),
            "p50_s": percentile(times, 50),
            "p95_s": percentile(times, 95),
            "planner_calls": sum(r["planner_calls"] for r in sample),
        }
        if judge:
            stats["saved_row_ocr"] = sum(r["ocr_success"] for r in sample)
        if all(type(row.get("verified")) is bool for row in sample):
            label = "executor_reported_verified" if external else "database_confirmed"
            stats[label] = sum(r["verified"] for r in sample)
        summary[arm] = stats
    if "agent" in summary and summary["agent"]["p50_s"] > 0:
        summary["reduction_pct"] = 100 * (
            1 - summary["compiled"]["p50_s"] / summary["agent"]["p50_s"]
        )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="Optional external pinned source cache")
    parser.add_argument("--planner", help="Trusted local route selector in module:function form")
    parser.add_argument("--no-ocr", action="store_true", help="Local SQLite verdict only")
    parser.add_argument("--rescore", type=Path, help="Folder containing rows.jsonl and final PNGs")
    args = parser.parse_args()
    if args.rescore and (args.planner or args.no_ocr):
        parser.error("Re-scoring takes screenshots only")
    out = output_dir(args.out)
    folder = args.source or out / "sources"
    notes, percentile = workload(folder)
    judge = None if args.no_ocr else screenshot_judge(folder)
    if args.rescore:
        root = args.rescore
        rows = [
            json.loads(line)
            for line in (root / "rows.jsonl").read_text(encoding="utf8").splitlines()
        ]
        kind = "external-screenshot-scoring"
    else:
        planner = None
        if args.planner:
            module, attr = args.planner.split(":", 1)
            planner = getattr(import_module(module), attr)
        root = out
        rows = measure(out, notes, planner)
        kind = "synthetic-message-desk"
    summary = assess(rows, root, notes, percentile, judge, external=args.rescore is not None)
    report = {
        "workload": kind,
        "source": COMMIT,
        "python": platform.python_version(),
        "os": platform.system(),
        "browser_channel": None if args.rescore else os.getenv("FLOWGUARD_CHANNEL", "chromium"),
        "planner": args.planner,
        "summary": summary,
        "rows": rows,
    }
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print("Report written to", out / "report.json")
    if not args.rescore and any(not r["verified"] for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
