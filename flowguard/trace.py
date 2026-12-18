"""Convert a reviewed, synthetic DevTools Recorder export into an in-memory draft."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from .compiler import ParameterBinder

_CSS = re.compile(
    r'(?:[a-z][a-z0-9-]*)?(#[a-zA-Z_][\w-]*|\[(?:name|data-testid)=("[\w-]+"|[\w-]+)\])'
)
_ARIA = re.compile(r'aria/([^\[\]{}]+?)(?:\[role="([\w-]+)"\])?')


def _url(raw: str) -> tuple[tuple[str, str], str]:
    if not isinstance(raw, str) or re.search(r"[\s\\{}]", raw):
        raise ValueError("Expected a static HTTP(S) URL")
    url = urlsplit(raw)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.path.startswith("//")
        or url.port == 0
    ):
        raise ValueError("Unsafe navigation URL")
    return (url.scheme, url.netloc), url.path or "/"


def _control(selectors: list) -> dict[str, str]:
    css, labels = set(), set()
    if not isinstance(selectors, list) or not selectors:
        raise ValueError("Expected Recorder selectors")
    for candidate in selectors:
        if isinstance(candidate, list) and len(candidate) == 1:
            candidate = candidate[0]
        if not isinstance(candidate, str) or not candidate:
            raise ValueError("Nested selectors are unsupported")
        if candidate.startswith(("xpath/", "pierce/", "text/")):
            continue
        if match := _ARIA.fullmatch(candidate):
            labels.add(match.group(1))
        elif _CSS.fullmatch(candidate):
            css.add(candidate)
        else:
            raise ValueError("Expected a stable CSS selector or a simple ARIA name")
    if len(css) != 1 or len(labels) > 1:
        raise ValueError("Expected exactly one CSS selector and at most one ARIA name")
    result = {"selector": css.pop()}
    if labels:
        result["label"] = labels.pop()
    return result


def from_recorder(
    recording: dict, samples: dict[str, str], *, submit_selector: str
) -> list[dict[str, str]]:
    """Parse without executing or saving. Callers review all pre-submit effects.

    Each change must equal one distinct sample. Reviewers must qualify native
    dropdowns with a select tag, since Recorder uses change for all controls.
    """
    steps = recording.get("steps") if isinstance(recording, dict) else None
    if not isinstance(steps, list) or not steps:
        raise ValueError("Expected a non-empty Recorder flow")
    submit = _CSS.fullmatch(submit_selector) if isinstance(submit_selector, str) else None
    if not submit:
        raise ValueError("Choose a stable submit selector")
    if not isinstance(samples, dict) or not samples:
        raise ValueError("Supply synthetic sample values")
    for name, value in samples.items():
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name)
            or ParameterBinder.is_secret_param(name)
            or not isinstance(value, str)
            or not value.strip()
            or "{{" in value
        ):
            raise ValueError("Expected named, non-secret synthetic strings")
    if len(set(samples.values())) != len(samples):
        raise ValueError("Each sample must be distinct")

    draft = []
    used = set()
    origin = None
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or step.get("target", "main") != "main" or step.get("frame"):
            raise ValueError("Only the main page is supported")
        kind = step.get("type")
        if index == 0 and kind == "setViewport":
            continue
        if kind == "navigate":
            raw = step.get("url")
            current, path = _url(raw)
            if "?" in raw or "#" in raw or (origin is not None and current != origin):
                raise ValueError("Use static same-origin paths without query or fragment")
            origin = current
            action = {"op": "goto", "value": path}
        elif origin and kind in ("change", "click"):
            action = _control(step.get("selectors"))
            css = action["selector"]
            key = _CSS.fullmatch(css).group(1).replace('"', "")
            if key == submit.group(1).replace('"', ""):
                if css != submit_selector or kind != "click" or index != len(steps) - 1:
                    raise ValueError("Submit must occur once, as the final click")
                action["op"] = "submit"
            elif kind == "click":
                action["op"] = "click"
            else:
                value = step.get("value")
                if value not in samples.values():
                    raise ValueError("Every change must exactly match a sample")
                action["value"], names = ParameterBinder.bind_value(value, samples)
                used.update(names)
                action["op"] = "select" if css.startswith(("select#", "select[")) else "fill"
            if kind == "click" and step.get("button", "primary") != "primary":
                raise ValueError("Only primary clicks are supported")
        else:
            raise ValueError("Unsupported step or missing initial navigation")

        # Navigation assertions may contain GET parameters. Inspect the origin
        # but never carry the raw assertion into the candidate plan.
        events = step.get("assertedEvents", [])
        if not isinstance(events, list) or any(
            not isinstance(e, dict)
            or e.get("type") != "navigation"
            or _url(e.get("url"))[0] != origin
            for e in events
        ):
            raise ValueError("Unsupported or cross-origin assertion")
        static = [path] if kind == "navigate" else [css, action.get("label", "")]
        if any(sample in part for sample in samples.values() for part in static):
            raise ValueError("Sample found in a static selector, label or path")
        draft.append(action)

    if not draft or draft[-1]["op"] != "submit" or used != samples.keys():
        raise ValueError("Expected all samples to be bound and one explicit final submit")
    return draft
