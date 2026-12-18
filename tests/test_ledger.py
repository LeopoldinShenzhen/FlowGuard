import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from flowguard.ledger import Busy, Conflict, Ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state" / "operations.sqlite"
        self.ledger = Ledger(self.path)

    def test_only_one_worker_can_arm(self):
        barrier = Barrier(8)

        def attempt(_):
            barrier.wait(timeout=10)
            worker = Ledger(self.path.with_name("fresh.sqlite"))
            try:
                owner = worker.claim("transfer", "alice")
            except Busy:
                return False
            worker.arm(owner, [])
            return True

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 1)

    def test_expired_owner_cannot_commit_or_unlock_successor(self):
        with patch("flowguard.ledger.time", return_value=100):
            old = self.ledger.claim("transfer", "alice", ttl=5)
        with patch("flowguard.ledger.time", return_value=105):
            with self.assertRaises(Busy):
                self.ledger.arm(old, [])
            new = self.ledger.claim("transfer", "alice")
            self.assertGreater(new.token, old.token)
            self.ledger.release(old)
            with self.assertRaises(Busy):
                self.ledger.arm(old, [])
            self.ledger.arm(new, [])
            with self.assertRaises(Busy):
                self.ledger.finish(old, {})
            with self.assertRaises(Busy):
                self.ledger.arm(new, [])
            self.ledger.finish(new, {"ok": True})

    def test_crash_after_arm_preserves_snapshot_and_blocks_resubmission(self):
        script = """
import os, sys
from flowguard.ledger import Ledger
db = Ledger(sys.argv[1])
claim = db.claim("transfer", "alice", ttl=60)
db.arm(claim, [{"id": "A", "name": "sensitive"}])
os._exit(17)
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.path)],
            cwd=Path(__file__).resolve().parents[1],
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, 17)
        ledger = Ledger(self.path)
        self.assertEqual(
            ledger.status("transfer"),
            {"operation_id": "transfer", "state": "pending", "leased": True},
        )
        with patch("flowguard.ledger.time", return_value=9_000_000_000):
            recovered = ledger.claim("transfer", "alice")
            self.assertEqual(recovered.state, "pending")
            self.assertEqual(recovered.before, [{"id": "A", "name": "sensitive"}])
            with self.assertRaises(Busy):
                ledger.arm(recovered, [])
            ledger.finish(recovered, {"signature": "valid"})
        ledger.release(recovered)
        replay = Ledger(self.path).claim("transfer", "alice")
        self.assertEqual(replay.state, "verified")
        self.assertEqual(replay.receipt, {"signature": "valid"})
        self.assertIsNone(replay.before)
        with self.assertRaises(Conflict):
            ledger.claim("transfer", "bob")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertIsNone(db.execute("SELECT baseline FROM operations").fetchone()[0])

    def test_release_distinguishes_before_and_after_intent(self):
        self.assertIsNone(self.ledger.status("transfer"))
        first = self.ledger.claim("transfer", "alice")
        with self.assertRaises(Conflict):
            self.ledger.claim("transfer", "bob")
        with self.assertRaises(Busy):
            self.ledger.finish(first, {})
        with self.assertRaises(ValueError):
            self.ledger.arm(first, [{"amount": float("nan")}])
        self.ledger.release(first)
        with self.assertRaises(Busy):
            self.ledger.arm(first, [])
        second = self.ledger.claim("transfer", "alice")
        self.assertEqual(second.state, "ready")
        self.ledger.arm(second, [])
        self.ledger.release(second)
        self.assertFalse(self.ledger.status("transfer")["leased"])
        third = self.ledger.claim("transfer", "alice")
        self.assertEqual((third.state, third.before), ("pending", []))
        with self.assertRaises(Busy):
            self.ledger.arm(third, [])
        with self.assertRaises(Busy):
            self.ledger.finish(second, {})

    def test_invalid_lease_cannot_poison_an_operation(self):
        for ttl in [0, -1, float("inf"), float("nan")]:
            with self.subTest(ttl=ttl), self.assertRaises(ValueError):
                self.ledger.claim("transfer", "alice", ttl=ttl)
        self.assertIsNone(self.ledger.status("transfer"))
