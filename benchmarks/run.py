"""Exercise Chromium and SQLite locally. All business data is synthetic."""

from __future__ import annotations

import argparse
import json
import os
import platform
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from flowguard import Engine, Workflow
from flowguard.demo import demo_session
from flowguard.signing import public_key, verify

from .audit import Report, Run, exit_code, render, schedule
from .output import output_dir

FAULTS = ["drift", "lost", "wrong_target", "wrong_amount", "duplicate", "extra", "missing"]


def run(rounds: int, destination: Path) -> int:
    if rounds < 1:
        raise ValueError("Expected a positive round count")
    destination = output_dir(destination)
    report = Report(
        ["python", "-m", "benchmarks.run", "--rounds", str(rounds)],
        "loopback expense desk",
        FAULTS,
        [],
        {},
        "independent SQLite read-back",
    )
    evidence = []
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        engine = Engine(directory)
        key = public_key(directory / "receipt.pub")
        for index, fault in enumerate(schedule(FAULTS, (len(FAULTS) + 1) * rounds)):
            params = {
                "target": f"E-{index + 1:03d}",
                "operation_id": f"trial-{index + 1}",
                "amount": f"{index + 10}.50",
                "memo": "Rail",
            }
            with demo_session(
                directory,
                drift=fault != "clean",
                fault="none" if fault in {"clean", "drift"} else fault,
            ) as (browser, steps, read):
                browser_version = browser.page.context.browser.version
                spec = Workflow("expense", "benchmark", steps)
                before = read()
                start = perf_counter()
                result = engine.run(spec, params, browser, read, authorize=lambda _: True)
                seconds = round(perf_counter() - start, 4)
                after = read()
                # Independent judge for the append-only test desk, intentionally
                # separate from the runtime's unordered delta comparison.
                correct = (
                    len(after) == len(before) + 1
                    and after[:-1] == before
                    and {k: v for k, v in after[-1].items() if k != "id"} == params
                )
                ok = result["status"] == "verified"
                if ok:
                    body = verify(key, "receipt", result["receipt"])
                    if body["request"] != spec.fingerprint(params):
                        raise AssertionError("Wrong receipt")
                if index == 0 and ok:
                    (destination / "receipt.json").write_text(
                        json.dumps(result["receipt"], indent=2) + "\n", encoding="utf-8"
                    )
                    (destination / "receipt.pub").write_bytes(
                        (directory / "receipt.pub").read_bytes()
                    )
                replay = engine.run(spec, params, browser, read, authorize=lambda _: True)
                repeated = read()
                if (
                    repeated != after
                    or replay["status"] != result["status"]
                    or (ok and replay["receipt"] != result["receipt"])
                ):
                    raise AssertionError(f"Unexpected second execution in {fault}")
                if fault == "drift" and not result["repairs"]:
                    raise AssertionError("DOM change did not trigger a repair")
                if fault == "lost" and result["mode"] != "reconciled":
                    raise AssertionError("The response was not dropped")
                if correct != (fault in {"clean", "drift", "lost"}):
                    raise AssertionError(f"Unexpected fault injection outcome: {fault}")
                report.runs.append(
                    Run(
                        index=index + 1,
                        fault=fault,
                        applied=fault != "clean",
                        detail=result["mode"],
                        request=params["operation_id"],
                        command_returncode=None,
                        reported_success=ok,
                        outcome="CONFIRMED" if correct else "INCORRECT",
                        observed=f"{len(after) - len(before)} inserts",
                        reasons=[result["reason"]] if "reason" in result else [],
                        seconds=seconds,
                    )
                )
                evidence.append(
                    {
                        "trial": index + 1,
                        "planner_calls": result["planner_calls"],
                        "repairs": result["repairs"],
                        "second_call": replay["mode"],
                        "additional_writes": len(repeated) - len(after),
                    }
                )
    payload = report.to_dict()
    payload["environment"] = {
        "os": platform.system(),
        "python": platform.python_version(),
        "playwright": version("playwright"),
        "channel": os.getenv("FLOWGUARD_CHANNEL") or "chromium",
        "browser_version": browser_version,
        "planner": "disabled",
    }
    payload["repeat_check"] = evidence
    (destination / "report.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(render(report))
    return exit_code(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument(
        "--out", type=Path, required=True, help="New directory outside the checkout"
    )
    args = parser.parse_args()
    raise SystemExit(run(args.rounds, args.out))
