"""One local chat-completion decision per cold workflow. No credentials or network fallback."""

import json
import os
import urllib.request


def planner(task: str, routes: dict[str, list[str]]) -> str:
    port = int(os.getenv("FLOWGUARD_LOCAL_PORT", "18447"))
    schema = {
        "type": "object",
        "properties": {"route": {"type": "string", "enum": list(routes)}},
        "required": ["route"],
        "additionalProperties": False,
    }
    payload = {
        "model": os.getenv("FLOWGUARD_LOCAL_MODEL", "qwen2.5-0.5b-instruct"),
        "temperature": 0,
        "max_tokens": 48,
        "seed": 42,
        "cache_prompt": False,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "choice", "schema": schema},
        },
        "messages": [
            {
                "role": "system",
                "content": "Choose a reviewed route to add a message to an exact patient match. Prefer direct exact search over browsing the directory. Return only the route key as JSON.",
            },
            {"role": "user", "content": json.dumps({"task": task, "routes": routes})},
        ],
    }
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        json.dumps(payload).encode(),
        {"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=60) as response:
        reply = json.load(response)
    selected = json.loads(reply["choices"][0]["message"]["content"])["route"]
    if selected not in routes:
        raise ValueError("Invalid local route")
    return selected
