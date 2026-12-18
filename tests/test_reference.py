import json
from pathlib import Path

from benchmarks.reference.report import score
from flowguard.signing import public_key, verify


def test_reference_values():
    report = score()
    assert report["openemr"]["reduction_pct_displayed"] == 44.3
    assert report["openemr"]["compiled"]["successes"] == 19
    assert report["openemr"]["compiled"]["total_api_calls"] == 0
    assert [report["lost_response"][name]["with_duplicates"] for name in ("arm0", "arm3")] == [8, 0]
    assert [
        report["faults"][name]["missed"] for name in ("screen", "effect_rest", "effect_full")
    ] == [54, 9, 0]


def test_sample_receipt():
    directory = Path(__file__).resolve().parents[1] / "benchmarks" / "sample"
    proof = json.loads((directory / "receipt.json").read_text())
    assert verify(public_key(directory / "receipt.pub"), "receipt", proof)["workflow"] == "expense"
