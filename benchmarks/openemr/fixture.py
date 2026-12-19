"""Local-only message UI, distinct from the actual OpenEMR application."""

import sqlite3
from contextlib import closing
from html import escape
from pathlib import Path
from urllib.parse import parse_qs

from flowguard import Workflow
from flowguard.browser import Browser

ORIGIN = "http://127.0.0.1:17789"
PATIENT = "Belford, Phil"


def workflow() -> Workflow:
    """Two reviewed lookup modes lead to the same synthetic chart."""

    def route(lookup):
        return [
            {"op": "goto", "value": "/"},
            {"op": "fill", "selector": "#query", "label": "Patient", "value": "{{target}}"},
            {
                "op": "click",
                "selector": "#" + lookup,
                "label": "Exact match" if lookup == "exact" else "Directory search",
            },
            {"op": "click", "selector": "#chart", "label": "Open chart"},
            {"op": "click", "selector": "#messages", "label": "Patient messages"},
            {"op": "fill", "selector": "#ref", "label": "Reference", "value": "{{operation_id}}"},
            {"op": "fill", "selector": "#note", "label": "Message", "value": "{{note}}"},
            {"op": "submit", "selector": "#save", "label": "Save"},
        ]

    return Workflow(
        "add_patient_message",
        "synthetic-desk-v1",
        route("exact"),
        {"alternate": route("directory")},
    )


_HTML = """<!doctype html><html lang="en"><meta charset="utf-8">
<title>Patient desk</title><style>
body {font:20px Arial,sans-serif;margin:36px}
input,textarea,button {font:inherit;padding:7px;margin:6px}
table {border-collapse:collapse;margin-top:30px}
th,td {text-align:left;padding:14px 18px;border-bottom:1px solid #999}
td:first-child {min-width:700px}
</style><h1>Patient desk</h1>
<section id="search"><label>Patient<input id="query"></label>
<button id="exact">Exact match</button>
<button id="directory">Directory search</button>
<button id="chart" hidden>Open chart</button></section>
<section id="record" hidden><b data-identity>__PATIENT__</b>
<button id="messages">Patient messages</button></section>
<form action="/save" method="post" hidden><label>Reference<input name="operation_id" id="ref"></label>
<label>Message<textarea name="note" id="note" required></textarea></label>
<button id="save">Save</button></form>
<script>
const el = id => document.getElementById(id);
const find = exact => {
 const query=el('query').value.trim().toLowerCase();
 const label=document.querySelector('[data-identity]').innerText.toLowerCase();
 el('chart').hidden=!(query && (exact ? label===query : label.includes(query)));
};
el('exact').onclick=()=>find(true);
el('directory').onclick=()=>find(false);
el('chart').onclick=()=>{el('search').hidden=true;el('record').hidden=false;};
el('messages').onclick=()=>{document.querySelector('form').hidden=false;};
</script>
"""


class Desk:
    """Fulfil all requests inside Playwright, including the SQLite-backed save."""

    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute(
                "CREATE TABLE notes(id INTEGER PRIMARY KEY,target TEXT,operation_id TEXT,note TEXT)"
            )

    def read(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in db.execute(
                    "SELECT cast(id as text) id,target,operation_id,note FROM notes ORDER BY notes.id"
                )
            ]

    def handle(self, route):
        request = route.request
        if request.url == ORIGIN + "/" and request.method == "GET":
            html = _HTML.replace("__PATIENT__", escape(PATIENT))
        elif request.url == ORIGIN + "/save" and request.method == "POST":
            data = parse_qs(request.post_data, strict_parsing=True)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "INSERT INTO notes(target,operation_id,note) VALUES(?,?,?)",
                    (PATIENT, data["operation_id"][0], data["note"][0]),
                )
            rows = "".join(
                "<tr><td>" + escape(row["note"]) + "</td><td>New</td></tr>"
                for row in reversed(self.read()[-5:])
            )
            html = (
                _HTML.split("<h1>")[0]
                + "<h1 data-committed>Patient messages</h1>"
                + ("<table><tr><th>Content</th><th>Status</th></tr>" + rows + "</table>")
            )
        else:
            return route.abort()
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    def attach(self, page):
        page.set_viewport_size({"width": 1280, "height": 800})
        page.route("**/*", self.handle)
        return Browser(page, base_url=ORIGIN)
