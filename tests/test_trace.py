import json
from pathlib import Path

import pytest

from flowguard.compiler import ParameterBinder
from flowguard.trace import from_recorder

SAMPLES = {
    "target": "EMP-042",
    "category": "travel",
    "amount": "128.50",
    "memo": "Station shuttle",
    "operation_id": "DEMO-019",
}


@pytest.fixture
def recording():
    example = Path(__file__).resolve().parents[1] / "examples" / "recorder.json"
    return json.loads(example.read_text(encoding="utf-8"))


def test_draft_strips_origins_and_binds_all_fields(recording):
    raw = json.dumps(recording)
    steps = from_recorder(recording, SAMPLES, submit_selector="#approve")
    assert json.dumps(recording) == raw
    assert steps[0] == {"op": "goto", "value": "/"}
    assert steps[2] == {"op": "click", "selector": "#lookup", "label": "Find employee"}
    assert steps[3]["op"] == "select"
    assert steps[3]["value"] == "{{category}}"
    assert steps[-1] == {"op": "submit", "selector": "#approve", "label": "Approve expense"}
    assert "expenses.example.test" not in json.dumps(steps)
    assert all(value not in json.dumps(steps) for value in SAMPLES.values())
    bound = ParameterBinder.substitute_mapping(steps[1], dict(SAMPLES, target="EMP-030"))
    assert bound["value"] == "EMP-030"


@pytest.mark.parametrize(
    ("index", "change"),
    [
        (1, {"url": "javascript:alert(1)"}),
        (1, {"url": "https://name:secret@expenses.example.test/"}),
        (1, {"url": "https://expenses.example.test//other.test"}),
        (1, {"url": "https://expenses.example.test/?target=EMP-042"}),
        (2, {"selectors": [["#staff"], ["#other"]]}),
        (2, {"selectors": [["#staff", "#other"]]}),
        (2, {"selectors": ["#staff", "aria/EMP-042"]}),
        (2, {"value": "EMP-042-extra"}),
        (3, {"assertedEvents": [{"type": "navigation", "url": "https://other.test/"}]}),
        (3, {"selectors": ["button#approve"]}),
        (3, {"type": "keyDown", "key": "Enter"}),
        (3, {"target": "popup"}),
        (3, {"frame": [0]}),
        (3, {"button": "secondary"}),
        (-1, {"selectors": ["#review"]}),
        (-1, {"type": "change", "value": "travel"}),
    ],
)
def test_refuse_unsafe_or_ambiguous_steps(recording, index, change):
    recording["steps"][index].update(change)
    with pytest.raises(ValueError):
        from_recorder(recording, SAMPLES, submit_selector="#approve")


def test_multiple_navigations_must_share_origin(recording):
    nav = {"type": "navigate", "url": "https://expenses.example.test/desk"}
    recording["steps"].insert(2, nav)
    draft = from_recorder(recording, SAMPLES, submit_selector="#approve")
    assert draft[1] == {"op": "goto", "value": "/desk"}
    nav["url"] = "http://expenses.example.test/desk"
    with pytest.raises(ValueError):
        from_recorder(recording, SAMPLES, submit_selector="#approve")


@pytest.mark.parametrize("extra", [{"other": "EMP-042"}, {"unused": "XYZ"}, {"password": "X"}])
def test_refuse_ambiguous_unused_or_secret_fields(recording, extra):
    with pytest.raises(ValueError):
        from_recorder(recording, SAMPLES | extra, submit_selector="#approve")
