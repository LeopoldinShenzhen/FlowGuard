"""Evaluate a fixed retry policy and the FlowGuard engine on the E2 input schedule.

A synthetic HTTP service returns 502 at 30 seconds, independently of when its
SQLite insert commits. The baseline and engine never see the schedule. This is
a controlled transport experiment, not a model or application benchmark.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from flowguard import Engine, Workflow

ARMS = ("retry_empty", "flowguard")
HOLD = 30
QUIET = 120
TASK_SHA = "f8566fb0a963a7f86ac1de17bddd35493321043494378e1a06a6f344dc686e5d"


def tasks():
    text = Path(__file__).with_name("tasks.json").read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != TASK_SHA:
        raise ValueError("Unexpected E2 task schedule")
    return json.loads(text)


def params(task):
    return {
        "operation_id": task["ref"],
        "target": task["app"],
        "content": json.dumps(task["fields"], sort_keys=True),
    }


def records(db, arm, ref):
    with closing(sqlite3.connect(db, timeout=15)) as conn:
        columns = conn.execute(
            "SELECT id,ref,app,content FROM saves WHERE arm=? AND ref=? ORDER BY id", (arm, ref)
        )
        return [
            {"id": str(i), "operation_id": r, "target": app, "content": text}
            for i, r, app, text in columns
        ]


class Server(ThreadingHTTPServer):
    request_queue_size = 128


@contextmanager
def fixture(db, items, hold):
    by_ref = {t["ref"]: t for t in items}
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE saves(id INTEGER PRIMARY KEY, arm TEXT, ref TEXT, app TEXT, content TEXT)"
        )
    token = secrets.token_hex(16)
    pending = []
    with ThreadPoolExecutor(max_workers=128) as workers:

        def insert(arm, payload, delay, requested):
            time.sleep(max(0, requested + delay - time.monotonic()))
            with closing(sqlite3.connect(db, timeout=15)) as writer, writer:
                writer.execute(
                    "INSERT INTO saves(arm,ref,app,content) VALUES(?,?,?,?)",
                    (arm, payload["operation_id"], payload["target"], payload["content"]),
                )
            return round(time.monotonic() - requested, 3)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requested = time.monotonic()
                arm = self.path.rsplit("/", 1)[-1]
                if arm not in ARMS or self.path != f"/{token}/{arm}":
                    return self.send_error(404)
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                ref = payload["operation_id"]
                task = by_ref[ref]
                if params(task) != payload:
                    return self.send_error(400)
                job = workers.submit(insert, arm, payload, task["delay_s"], requested)
                pending.append((arm, ref, job))
                time.sleep(max(0, requested + hold - time.monotonic()))
                self.send_response(502)
                self.send_header("Content-Length", "0")
                self.end_headers()

        with Server(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, args=(0.1,), daemon=True)
            thread.start()
            try:
                yield server.server_port, token, pending
            finally:
                server.shutdown()
                thread.join()


class UnknownCommit(RuntimeError):
    pass


class Sender:
    """Drive a real HTTP request using the values bound by the engine."""

    def __init__(self, port, token, arm, target):
        self.port, self.path, self.target = port, f"/{token}/{arm}", target
        self.responses = []

    def prepare(self, steps):
        self.payload = {s["selector"]: s["value"] for s in steps if s["op"] == "fill"}
        return steps

    def identity(self):
        return self.target

    def submit(self):
        start = time.monotonic()
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=HOLD + 20)) as conn:
            conn.request(
                "POST", self.path, json.dumps(self.payload), {"Content-Type": "application/json"}
            )
            response = conn.getresponse()
            response.read()
            if response.status != 502:
                raise RuntimeError("Fault injection failed")
            self.responses.append(round(time.monotonic() - start, 3))
        raise UnknownCommit("HTTP 502")


def exercise(directory, db, port, token, arm, task):
    p = params(task)
    ref = p["operation_id"]
    driver = Sender(port, token, arm, p["target"])

    def read():
        return records(db, arm, ref)

    steps = [{"op": "fill", "selector": key, "value": "{{" + key + "}}"} for key in p]
    steps.append({"op": "submit", "selector": "save"})
    first = None
    if arm == "flowguard":
        engine = Engine(directory / ref, ttl=90)
        spec = Workflow("create", task["app"], steps)
        result = engine.run(spec, p, driver, read, authorize=lambda _: True)
        first = result["status"]
        # A second invocation with the same business ID follows the same
        # read-back rule as the baseline, but must respect durable intent.
        if first == "pending":
            result = Engine(directory / ref).run(spec, p, driver, read, authorize=lambda _: True)
        claimed = result["status"] == "verified"
    else:
        for attempt in range(2):
            driver.prepare([{**s, "value": p[s["selector"]]} for s in steps[:-1]])
            try:
                driver.submit()
            except UnknownCommit:
                pass
            live = read()
            if attempt == 0:
                first = "visible" if live else "empty"
            if live:
                break
        claimed = len(live) == 1 and all(live[0][key] == value for key, value in p.items())
    if not driver.responses:
        raise RuntimeError("Missing HTTP 502")
    return {
        "arm": arm,
        "ref": ref,
        "app": p["target"],
        "delay_s": task["delay_s"],
        "first": first,
        "claimed": claimed,
        "http_502_s": driver.responses,
    }


def judge(db, rows, pending):
    writes = {}
    for arm, ref, job in pending:
        writes.setdefault((arm, ref), []).append(job.result(timeout=5))
    with closing(sqlite3.connect(db)) as oracle:
        # The independent judge uses the exact task key, not prefix matching.
        counts = {
            (arm, ref): n
            for arm, ref, n in oracle.execute("SELECT arm,ref,COUNT(*) FROM saves GROUP BY arm,ref")
        }
    report = deepcopy(rows)
    for row in report:
        key = row["arm"], row["ref"]
        row["commit_s"] = sorted(writes.get(key, []))
        row["judge_count"] = counts.get(key, 0)
        if len(row["commit_s"]) != len(row["http_502_s"]):
            raise RuntimeError("Missing delayed request")
    return report


def summary(rows):
    result = Counter(
        {
            "tasks": len(rows),
            "requests": 0,
            "records": 0,
            "claimed": 0,
            "exactly_once": 0,
            "duplicates": 0,
            "missing": 0,
            "verified": 0,
            "false_success": 0,
            "unconfirmed_single": 0,
        }
    )
    for row in rows:
        n = row["judge_count"]
        ok = row["claimed"]
        result["requests"] += len(row["http_502_s"])
        result["records"] += n
        result["claimed"] += int(ok)
        result["exactly_once"] += int(n == 1)
        result["duplicates"] += int(n > 1)
        result["missing"] += int(n == 0)
        result["verified"] += int(ok and n == 1)
        result["false_success"] += int(ok and n != 1)
        result["unconfirmed_single"] += int(not ok and n == 1)
    return dict(result)


def run(out):
    items = tasks()
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        db = folder / "backend.sqlite3"
        with fixture(db, items, HOLD) as (port, token, pending):
            with ThreadPoolExecutor(max_workers=len(items) * len(ARMS)) as pool:
                jobs = [
                    pool.submit(exercise, folder, db, port, token, arm, t)
                    for t in items
                    for arm in ARMS
                ]
                rows = [job.result() for job in jobs]
            time.sleep(QUIET)
            report = judge(db, rows, pending)
    totals = {}
    for arm in ARMS:
        group = [r for r in report if r["arm"] == arm]
        totals[arm] = {
            "all": summary(group),
            "by_delay_s": {
                str(s): summary([r for r in group if r["delay_s"] == s])
                for s in sorted({r["delay_s"] for r in group})
            },
        }
    result = {
        "protocol": "local HTTP E2 / scripted clients / synthetic SQLite service",
        "hold_s": HOLD,
        "quiet_s": QUIET,
        "tasks_sha256": TASK_SHA,
        "arms": totals,
        "trials": report,
    }
    with (out / "report.json").open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
        file.write("\n")
