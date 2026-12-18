"""Loopback-only expense desk with real forms and a separately queried SQLite ledger.

The application deliberately has no unique constraint on operation_id. Any
duplicate caused by retrying a write is visible to the verifier. Use synthetic
data only. The app has no authentication and is not a production service.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

from .browser import Browser, browser_page

FAULTS = (
    "none",
    "lost",
    "identity",
    "wrong_target",
    "wrong_amount",
    "missing",
    "duplicate",
    "extra",
)


def expense_steps() -> list[dict]:
    """A demonstration trace with relative paths, safe to cache across sessions."""
    return [
        {"op": "goto", "value": "/"},
        {"op": "fill", "selector": "#staff", "label": "Employee ID", "value": "{{target}}"},
        {"op": "click", "selector": "#lookup", "label": "Find employee"},
        {"op": "select", "selector": "#category", "label": "Category", "value": "travel"},
        {"op": "fill", "selector": "#amount", "label": "Amount", "value": "{{amount}}"},
        {"op": "fill", "selector": "#memo", "label": "Memo", "value": "{{memo}}"},
        {"op": "fill", "selector": "#reference", "label": "Reference", "value": "{{operation_id}}"},
        {"op": "click", "selector": "#review", "label": "Review"},
        {"op": "submit", "selector": "#approve", "label": "Approve expense"},
    ]


_HEADER = """<!doctype html>
<html lang="en"><meta charset="utf-8"><title>FlowGuard · Expense desk</title>
<style>
 body{font:16px/1.5 system-ui;background:#f2f5f7;color:#183044;margin:6vh auto;width:min(90%,460px)}
 form{background:white;border:1px solid #d8dfe6;border-radius:16px;padding:28px;display:grid;gap:12px}
 input,select,button{font:inherit;padding:9px 14px;border:1px solid #aab9c8;border-radius:8px}
 button{background:#126453;color:white;cursor:pointer} strong{color:#126453}
</style>
<body><small>FLOWGUARD / FINANCE</small><h1>Expense desk</h1>"""

_SEARCH = """<form action="/expense">
<label for="staff">Employee ID</label><input id="staff" name="target" required>
<button id="lookup">Find employee</button></form>"""

_EXPENSE = """<form id="expense">
<div>Employee <strong data-identity>{target}</strong></div>
<input type="hidden" name="target" value="{target}">
<label for="category">Category</label><select id="category" required>
<option value="">Choose one</option><option value="travel">Travel</option></select>
<label for="{amount}">Amount</label><input id="{amount}" name="amount" required>
<label for="memo">Memo</label><input id="memo" name="memo">
<label for="reference">Reference</label><input id="reference" name="operation_id" required>
<button type="button" id="review">Review</button>
<button type="submit" id="approve" hidden>Approve expense</button>
<output></output></form>"""

_SCRIPT = """<script>
const form = document.querySelector('#expense');
const approve = document.querySelector('#approve');
const statusLine = form.querySelector('output');
document.querySelector('#review').onclick = () => {
  if (!form.reportValidity()) return;
  statusLine.textContent = 'Review amount: ' + form.elements.amount.value;
  approve.hidden = false;
};
form.onsubmit = async event => {
  event.preventDefault();
  approve.disabled = true;
  try {
    const response = await fetch('/approve', {
      method: 'POST', body: new URLSearchParams(new FormData(form))
    });
    if (!response.ok) throw new Error();
    statusLine.textContent = 'Approved';
    statusLine.dataset.committed = '';
  } catch {
    statusLine.textContent = 'Confirmation unavailable';
    statusLine.dataset.failed = '';
  }
};
</script>"""


def _post(db: Path, entry: dict[str, str], fault: str) -> None:
    """Inject silent corruption or omission while still returning a positive UI status."""
    rows = [entry]
    if fault == "missing":
        rows = []
    elif fault == "wrong_target":
        entry["target"] += "-other"
    elif fault == "wrong_amount":
        entry["amount"] = "2.00" if entry["amount"] == "1.00" else "1.00"
    elif fault == "duplicate":
        rows.append(entry)
    elif fault == "extra":
        rows.append(dict(entry, target="unrelated", operation_id=entry["operation_id"] + "-other"))
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executemany(
            "INSERT INTO expenses(target, amount, memo, operation_id) "
            "VALUES (:target, :amount, :memo, :operation_id)",
            rows,
        )


def _handler(db: Path, drift: bool, fault: str):
    class Desk(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # URLs contain employee identifiers.

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/":
                body = _SEARCH
            elif url.path == "/expense":
                target = parse_qs(url.query).get("target", [""])[0]
                if fault == "identity":
                    target += "-other"
                body = (
                    _EXPENSE.format(target=escape(target), amount="cost-v2" if drift else "amount")
                    + _SCRIPT
                )
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((_HEADER + body + "</body></html>").encode())

        def do_POST(self):
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if self.path != "/approve" or self.headers.get("Origin") != origin:
                return self.send_error(403)
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 65536:
                    return self.send_error(413)
                params = parse_qs(self.rfile.read(size).decode(), keep_blank_values=True)
                entry = {
                    key: params[key][0] for key in ("target", "amount", "memo", "operation_id")
                }
            except (KeyError, ValueError):
                return self.send_error(400)
            _post(db, entry, fault)
            if fault == "lost":
                # Drop the HTTP response only after SQLite has committed.
                self.close_connection = True
                return
            self.send_response(204)
            self.end_headers()

    return Desk


@contextmanager
def demo_session(directory: Path, *, drift: bool = False, fault: str = "none"):
    """Yield a browser driver, parameterized trace and independent ledger reader.

    Reuse the directory across runs for durable state. Set drift=True to rename
    the amount control without changing its accessible name.
    """
    if fault not in FAULTS:
        raise ValueError(f"Unknown fault: {fault}")
    directory.mkdir(parents=True, exist_ok=True)
    db = directory / "expenses.sqlite3"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS expenses (id INTEGER PRIMARY KEY, "
            "target TEXT, amount TEXT, memo TEXT, operation_id TEXT)"
        )

    def read_rows() -> list[dict[str, str]]:
        with closing(sqlite3.connect(db)) as reader:
            reader.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in reader.execute(
                    "SELECT CAST(id AS TEXT) AS id, target, amount, memo, operation_id "
                    "FROM expenses ORDER BY expenses.id"
                )
            ]

    with ThreadingHTTPServer(("127.0.0.1", 0), _handler(db, drift, fault)) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            with browser_page() as page:
                driver = Browser(
                    page,
                    base_url=f"http://127.0.0.1:{server.server_port}",
                    failure_selector="[data-failed]",
                )
                yield driver, expense_steps(), read_rows
        finally:
            server.shutdown()
            thread.join()
