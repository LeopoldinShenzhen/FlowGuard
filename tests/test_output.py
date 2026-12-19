"""Protect local benchmark reports and avoid writes during CLI preflight."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from benchmarks.output import ROOT, output_dir
from flowguard.cli import main
from flowguard.engine import Engine
from flowguard.signing import public_key, verify


def test_reports_must_stay_outside_checkout(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        output_dir(ROOT / "benchmarks" / "ignored")
    with pytest.raises(ValueError, match="outside"):
        output_dir(ROOT.parent / ROOT.name / ".." / ROOT.name)
    out = output_dir(tmp_path / "local")
    (out / "existing").write_text("keep")
    with pytest.raises(ValueError, match="empty"):
        output_dir(out)
    assert (out / "existing").read_text() == "keep"


def test_receipt_conflict_precedes_submission(tmp_path):
    previous = tmp_path / "test.json"
    previous.write_text("{}")
    with patch("flowguard.cli.demo_session") as session:
        status = main(
            [
                "--state",
                str(tmp_path),
                "demo",
                "--operation-id",
                "example",
                "--receipt",
                str(previous),
            ]
        )
        assert status != 0
        session.assert_not_called()


def test_malformed_proof_is_not_accepted(tmp_path):
    key = Engine(tmp_path).key.public_key()
    for payload in (
        None,
        [],
        "raw",
        {},
        {"schema": "flowguard.receipt/v1", "body": 3, "signature": 42},
    ):
        with pytest.raises(ValueError):
            verify(key, "receipt", payload)


def test_parallel_engine_initialization_pins_one_key(tmp_path: Path):
    def open_engine(_):
        return Engine(tmp_path).key.public_key().public_bytes_raw()

    with ThreadPoolExecutor(max_workers=8) as pool:
        keys = set(pool.map(open_engine, range(16)))
    assert keys == {public_key(tmp_path / "receipt.pub").public_bytes_raw()}
