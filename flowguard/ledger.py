"""Durable write intents for a single host, shared by threads and processes.

Only a successful arm() authorizes one submission. Once armed, even an
expired lease grants the next owner permission to reconcile only. The
external application never participates in a SQLite transaction.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep, time
from typing import Literal


class Conflict(RuntimeError):
    """The same operation identifier was used for a different payload."""


class Busy(RuntimeError):
    """A different owner holds the lease or a transition is no longer valid."""


@dataclass(frozen=True)
class Claim:
    """Snapshot at lease acquisition. The durable row governs transitions."""

    operation_id: str
    token: int
    state: Literal["ready", "pending", "verified"]
    before: list[dict] | None
    receipt: dict | None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS operations (
    operation_id TEXT PRIMARY KEY NOT NULL,
    fingerprint TEXT NOT NULL,
    token INTEGER NOT NULL,
    expires REAL,
    state TEXT NOT NULL,
    baseline TEXT,
    receipt TEXT,
    CHECK (
        (state='ready' AND baseline IS NULL AND receipt IS NULL) OR
        (state='pending' AND baseline IS NOT NULL AND receipt IS NULL) OR
        (state='verified' AND baseline IS NULL AND receipt IS NOT NULL AND expires IS NULL)
    )
)
"""


class Ledger:
    """File-backed operation log. Keep the database on a local filesystem."""

    def __init__(self, path: str | Path):
        if not str(path) or str(path) == ":memory:":
            raise ValueError("A persistent ledger path is required")
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Concurrent first opens can race to switch the journal mode. SQLite
        # may return SQLITE_BUSY immediately during this lock upgrade.
        deadline = monotonic() + 5
        while True:
            try:
                with self._db(write=False) as db:
                    if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                        raise RuntimeError("Ledger requires SQLite WAL mode")
                    db.execute(_SCHEMA)
                break
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY or monotonic() >= deadline:
                    raise
                sleep(0.025)

    @contextmanager
    def _db(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            if write:
                # Acquire the writer lock before checking a lease against the clock.
                db.execute("BEGIN IMMEDIATE")
            yield db

    def claim(self, operation_id: str, fingerprint: str, ttl: float = 60) -> Claim:
        """Acquire a fresh lease, or return the already verified receipt."""
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise ValueError("Operation ID is required")
        if not isinstance(fingerprint, str) or not fingerprint.strip():
            raise ValueError("Fingerprint is required")
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("Lease lifetime must be finite and positive")

        with self._db() as db:
            row = db.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            now = time()
            if row is None:
                db.execute(
                    """INSERT INTO operations
                       (operation_id, fingerprint, token, expires, state)
                       VALUES (?, ?, 1, ?, 'ready')""",
                    (operation_id, fingerprint, now + ttl),
                )
                return Claim(operation_id, 1, "ready", None, None)

            if row["fingerprint"] != fingerprint:
                raise Conflict("Operation ID is bound to another payload")
            if row["state"] == "verified":
                return Claim(
                    operation_id, row["token"], "verified", None, json.loads(row["receipt"])
                )
            if row["expires"] is not None and row["expires"] > now:
                raise Busy("Operation lease is held")

            token = row["token"] + 1
            db.execute(
                "UPDATE operations SET token=?, expires=? WHERE operation_id=?",
                (token, now + ttl, operation_id),
            )
            before = json.loads(row["baseline"]) if row["state"] == "pending" else None
            return Claim(operation_id, token, row["state"], before, None)

    def arm(self, claim: Claim, before: list[dict]) -> None:
        """Persist the pre-write snapshot and consume the sole dispatch permit."""
        if not isinstance(before, list) or any(not isinstance(r, dict) for r in before):
            raise TypeError("The pre-write snapshot must be a list of rows")
        baseline = json.dumps(before, allow_nan=False)
        with self._db() as db:
            changed = db.execute(
                """UPDATE operations SET state='pending', baseline=?
                   WHERE operation_id=? AND token=? AND state='ready' AND expires>?""",
                (baseline, claim.operation_id, claim.token, time()),
            )
            if changed.rowcount != 1:
                raise Busy("Submission blocked by lease or operation state")

    def finish(self, claim: Claim, receipt: dict) -> None:
        """Store a verified receipt and retire the potentially sensitive snapshot."""
        if not isinstance(receipt, dict):
            raise TypeError("A receipt must be a dictionary")
        payload = json.dumps(receipt, allow_nan=False)
        with self._db() as db:
            changed = db.execute(
                """UPDATE operations
                   SET state='verified', receipt=?, baseline=NULL, expires=NULL
                   WHERE operation_id=? AND token=? AND state='pending' AND expires>?""",
                (payload, claim.operation_id, claim.token, time()),
            )
            if changed.rowcount != 1:
                raise Busy("Verification blocked by lease or operation state")

    def release(self, claim: Claim) -> None:
        """Drop this lease without changing the durable write intent."""
        with self._db() as db:
            db.execute(
                """UPDATE operations SET expires=NULL
                   WHERE operation_id=? AND token=? AND state!='verified'""",
                (claim.operation_id, claim.token),
            )

    def status(self, operation_id: str) -> dict | None:
        """Return progress without exposing business rows, receipts or tokens."""
        with self._db(write=False) as db:
            row = db.execute(
                "SELECT state, expires FROM operations WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "operation_id": operation_id,
            "state": row["state"],
            "leased": row["expires"] is not None and row["expires"] > time(),
        }
