"""Load narrowly scoped functions and datasets from immutable, verified blobs."""

import ast
import base64
import csv
import difflib
import hashlib
import json
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

COMMIT = "22e2b3f18810ba74510e77fd57e8f80ad0593e6d"
# Git blobs at COMMIT, plus an independent SHA-256 pin on the exact source bytes.
BLOBS = {
    "LICENSE": (
        "8b0f2ed3a1ecd5853dddb7ce338d6c0d2e7a27a4",
        "4293dac082cb1db38467bc51333229167661390e0879bff2e63d6bc90a0d8500",
    ),
    "tasks": (
        "3ef5426632b580f0e743c8fb091841cbc8ee7048",
        "8c2ee435ac8e40acba32df4823f7f033ade60a25d22132bca55b201fa7f91235",
    ),
    "judge": (
        "099f6e68457d5289e0a4cf64f6553043a8d013bc",
        "d823f244fdf423381cd30b7f6a2bb6322bf6ed4ee79634c670ae583f5bc48bbc",
    ),
    "percentile": (
        "caca43d766fb77a29ed1676be073b3b20f26d0c2",
        "a59c22193fdb67827edb7d4fce7a5610951c2763e7d50753720617d96b1b8c18",
    ),
}


def source(key: str, folder: Path) -> str:
    """Check all source bytes, including offline cache hits, before use."""
    blob, expected = BLOBS[key]
    file = folder / key
    if file.exists():
        raw = file.read_bytes()
    else:
        req = urllib.request.Request(
            f"https://api.github.com/repositories/627024850/git/blobs/{blob}"
        )
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    raw = base64.b64decode(json.load(response)["content"])
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2)
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Unexpected source digest for {key}")
    if not file.exists():
        file.write_bytes(raw)
    return raw.decode()


def selected(src, names, env):
    """Load named definitions from a pinned blob without running the full module."""
    tree = ast.parse(src)
    tree.body = [
        node
        for node in tree.body
        if (
            isinstance(node, (ast.FunctionDef, ast.ClassDef))
            and node.name in names
            or isinstance(node, ast.Assign)
            and getattr(node.targets[0], "id", "") in names
        )
    ]
    exec(compile(tree, "<verified definitions>", "exec"), env)
    if names - env.keys():
        raise RuntimeError("Missing pinned definitions")


def workload(folder: Path):
    """Resolve a workload manifest to exact original inputs. No historic results."""
    if folder.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Source cache must be outside the checkout")
    folder.mkdir(parents=True, exist_ok=True)
    source("LICENSE", folder)
    env = {"__name__": __name__}
    selected(source("tasks", folder), {"_COMPILED_NOTES", "_AGENT_NOTES", "note_for"}, env)
    selected(source("percentile", folder), {"_percentile"}, env)
    notes = {}
    with Path(__file__).with_name("tasks.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = row["arm"], int(row["index"])
            if key in notes:
                raise ValueError("Duplicated trial")
            note = env["note_for"](*key)
            if hashlib.sha256(note.encode()).hexdigest() != row["note_sha256"]:
                raise ValueError("Task identity mismatch")
            notes[key] = note
    if set(notes) != set(trials()):
        raise ValueError("Incomplete task manifest")
    return notes, env["_percentile"]


def trials():
    return [(arm, i) for arm, n in (("compiled", 20), ("agent", 10)) for i in range(n)]


def screenshot_judge(folder: Path):
    """Adapt RapidOCR boxes to the original saved-message contract."""
    import cv2
    import numpy as np
    from pydantic import BaseModel
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)

    def decode(png):
        return cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)

    def ocr(png):
        words, _ = engine(decode(png))
        lines = []
        for box, text, score in words or ():
            xs, ys = zip(*box, strict=True)
            x, y = int(min(xs)), int(min(ys))
            lines.append(
                SimpleNamespace(
                    text=text,
                    confidence=float(score),
                    region=(x, y, int(max(xs)) - x, int(max(ys)) - y),
                )
            )
        return lines

    def upscale_png(png):
        enlarged = cv2.resize(decode(png), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        return cv2.imencode(".png", enlarged)[1].tobytes()

    env = dict(
        ocr=ocr,
        upscale_png=upscale_png,
        OcrLine=SimpleNamespace,
        BaseModel=BaseModel,
        difflib=difflib,
        __name__=__name__,
    )

    selected(
        source("judge", folder),
        {
            "verify_note_saved",
            "_squash",
            "_score_note",
            "_saved_message_note_lines",
            "NoteVerifyResult",
        },
        env,
    )
    return env["verify_note_saved"]
