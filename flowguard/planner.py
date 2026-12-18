"""Optional chat-completions route selection. No field values or browser access."""

import json
import os
import urllib.request
from urllib.parse import urlsplit


class ChatPlanner:
    def __init__(self, url: str, model: str, *, timeout: float = 15):
        parts = urlsplit(url)
        if parts.scheme != "https" and not (
            parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Use HTTPS or a loopback model endpoint")
        self.url, self.model, self.timeout = url, model, timeout

    def __call__(self, task: str, routes: dict[str, list[str]]) -> str:
        """Choose from reviewed routes using only workflow metadata."""
        data = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": 'Select the best reviewed route. Reply only as JSON {"route":"<key>"}. ',
                },
                {"role": "user", "content": json.dumps({"task": task, "routes": routes})},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if token := os.getenv("FLOWGUARD_MODEL_KEY"):
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(self.url, json.dumps(data).encode(), headers)
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            content = json.load(response)["choices"][0]["message"]["content"]
        route = json.loads(content)["route"]
        if route not in routes:
            raise ValueError("Planner selected an unreviewed route")
        return route
