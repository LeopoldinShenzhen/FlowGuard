"""Fault schedule, outcomes and reporting. See NOTICE for attribution."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

FORMAT = "flowguard.audit/v1"


@dataclass
class Run:
    index: int
    fault: str
    applied: bool
    detail: str
    request: str
    command_returncode: int | None
    reported_success: bool
    outcome: str
    observed: str
    reasons: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def measured(self) -> bool:
        """The fault was applied (or the run is clean) and the store was read."""

        if self.outcome == "NOT READ":
            return False
        if self.outcome == "UNCERTAIN" and self.observed == "unknown":
            return False
        return self.fault == "clean" or self.applied

    @property
    def bad(self) -> bool:
        return self.outcome != "CONFIRMED"

    @property
    def missed(self) -> bool:
        return self.measured and self.bad and self.reported_success

    @property
    def false_alarm(self) -> bool:
        return self.measured and not self.bad and not self.reported_success


@dataclass
class Report:
    command: list[str]
    upstream: str
    faults: list[str]
    runs: list[Run]
    not_run: dict[str, str]
    success_rule: str

    def summary(self) -> dict[str, dict[str, int]]:
        rows: dict[str, dict[str, int]] = {}
        for name in ["clean", *self.faults]:
            runs = [r for r in self.runs if r.fault == name]
            measured = [r for r in runs if r.measured]
            rows[name] = {
                "runs": len(runs),
                "measured": len(measured),
                "bad_saves": sum(r.bad for r in measured),
                "missed": sum(r.missed for r in measured),
                "caught": sum(r.bad and not r.reported_success for r in measured),
                "false_alarms": sum(r.false_alarm for r in measured),
            }
        return rows

    def totals(self) -> dict[str, int]:
        rows = self.summary().values()
        return {
            key: sum(row[key] for row in rows)
            for key in ("measured", "bad_saves", "missed", "caught", "false_alarms")
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "command": self.command,
            "upstream": self.upstream,
            "success_rule": self.success_rule,
            "faults": self.faults,
            "not_run": self.not_run,
            "summary": self.summary(),
            "totals": self.totals(),
            "runs": [
                {
                    **asdict(r),
                    "measured": r.measured,
                    "bad": r.bad,
                    "missed": r.missed,
                    "false_alarm": r.false_alarm,
                }
                for r in self.runs
            ],
        }


def schedule(faults: Sequence[str], runs: int) -> list[str]:
    """Start each round with a control, then rotate through faults."""

    order = ["clean", *faults]
    return [order[i % len(order)] for i in range(runs)]


def render(report: Report) -> str:
    lines = [
        f"{'fault':<15}{'runs':>5}{'bad saves':>11}{'check said OK':>15}"
        f"{'caught':>8}{'false alarms':>14}"
    ]
    for name, row in report.summary().items():
        runs = str(row["measured"])
        if row["measured"] != row["runs"]:
            runs += f"/{row['runs']}"
        lines.append(
            f"{name:<15}{runs:>5}{row['bad_saves']:>11}{row['missed']:>15}"
            f"{row['caught']:>8}{row['false_alarms']:>14}"
        )
    total = report.totals()
    clean = report.summary()["clean"]
    lines += [
        "",
        f"Your check ({report.success_rule}) reported success on "
        f"{total['missed']} of {total['bad_saves']} bad saves.",
        f"False alarms: {clean['false_alarms']} of {clean['measured']} clean runs, "
        f"{total['false_alarms'] - clean['false_alarms']} on faulted runs whose "
        "write still landed correctly.",
    ]
    skipped = [r for r in report.runs if not r.measured]
    if skipped:
        lines.append(
            f"{len(skipped)} run(s) not measured (fault not applied or store "
            "unreadable); see the JSON report."
        )
    if report.not_run:
        lines.append("Not run: " + ", ".join(sorted(report.not_run)) + ".")
    return "\n".join(lines)


def exit_code(report: Report) -> int:
    """0 when every bad save was caught with no false alarms, else 1."""

    total = report.totals()
    if total["measured"] == 0:
        return 2
    return 0 if total["missed"] == 0 and total["false_alarms"] == 0 else 1
