"""Project published observations onto numeric outcomes and experiment keys."""

import csv
import hashlib
import io
import json
import urllib.request
from pathlib import Path


def source(repo_id: int, commit: str, path: str, sha256: str) -> dict:
    url = f"https://api.github.com/repositories/{repo_id}/contents/{path}?ref={commit}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw+json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError(f"Unexpected input digest for {path}")
    return json.loads(raw)


def project(rows, fields: str) -> str:
    """Preserve row order and numeric precision. Store boolean fields as 0/1."""
    columns = fields.split()
    data = io.StringIO()
    writer = csv.writer(data, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        values = (row[column] for column in columns)
        writer.writerow(int(v) if isinstance(v, bool) else v for v in values)
    return data.getvalue()


def extracts():
    snapshot = "22e2b3f18810ba74510e77fd57e8f80ad0593e6d"
    emr = source(
        627024850,
        snapshot,
        "packages/flow/benchmark/openemr/results.json",
        "30de6dbb43ad0db4fd8b55737d765d06747b896ffae04522b6957d567dcfd89c",
    )
    yield (
        "openemr.csv",
        project(
            (row for rows in emr["runs"].values() for row in rows),
            "arm i wall_s success actions api_calls",
        ),
    )
    faults = source(
        627024850,
        snapshot,
        "packages/flow/benchmark/effect_e2e/results.json",
        "35b577939f63f02580df283e478d6a729fd86bc4a4bb200bdcb0778ed4b773d0",
    )
    yield "faults.csv", project(faults["runs"], "arm scenario i gt_correct reported_success")
    e2 = source(
        1135998197,
        "360276d8c5ee4dc1820aac0a1835e4fce30dd739",
        "docs/eval_results/commitjit_v3/ledgers/regime3_e2_dropped_ack_results.json",
        "c861350362865dfc71a054f2b0f9b366ca277a58dc26d23a3be93aec7113fe79",
    )
    yield (
        "lost_response.csv",
        project(
            (dict(row, arm=arm) for arm, rows in e2["per_item"].items() for row in rows.values()),
            "arm seed app delay_s judge_count save_requests_sent system_claimed_done",
        ),
    )


if __name__ == "__main__":
    # Regenerate into an empty location, leaving the distributed observations intact.
    out = Path("reference-extract")
    out.mkdir()
    for filename, content in extracts():
        (out / filename).write_text(content, encoding="utf-8", newline="")
