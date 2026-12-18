"""Parameter binding and durable plans. See NOTICE for attribution."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

COMPILED_PLAN_SCHEMA = "flowguard.plan/v1"
_SECRET_NAME_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "auth",
    "credential",
    "ssn",
    "cvv",
    "pin",
)
_TEMPLATE_VAR_RE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,127}$")


class ParameterBinder:
    """Bind concrete runtime parameter values into ``{{param_name}}`` templates.

    Matches longer parameter values before shorter ones, refuses empty
    parameter values, and protects secret-named parameters so raw secret values
    are never persisted in compiled plans.
    """

    @staticmethod
    def is_secret_param(name: str) -> bool:
        lowered = name.strip().lower()
        return any(token in lowered for token in _SECRET_NAME_TOKENS)

    @classmethod
    def validate_params(cls, params: Mapping[str, Any]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for key, raw_val in params.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("Parameter names must be non-empty strings.")
            if raw_val is None:
                raise ValueError(f"Parameter {key!r} must not be None.")
            val_str = str(raw_val)
            if not val_str.strip():
                raise ValueError(f"Parameter {key!r} must not be empty.")
            cleaned[key.strip()] = val_str
        return cleaned

    @classmethod
    def bind_value(
        cls,
        value: str,
        params: Mapping[str, Any],
    ) -> tuple[str, tuple[str, ...]]:
        """Replace concrete parameter values in ``value`` with ``{{name}}``."""
        validated = cls.validate_params(params)
        if not value:
            return value, ()

        # Single-pass regex alternation ordered by value length descending so
        # longer values match before substrings and already-inserted {{name}}
        # placeholders can never be re-matched by another parameter's value.
        ordered = sorted(
            validated.items(),
            key=lambda kv: (-len(kv[1]), kv[0]),
        )
        val_to_name: dict[str, str] = {}
        for pname, pval in ordered:
            val_to_name.setdefault(pval, pname)
        if not val_to_name:
            return value, ()

        pattern = re.compile("|".join(re.escape(v) for v in val_to_name))
        bound_names: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            pname = val_to_name[match.group(0)]
            if pname not in bound_names:
                bound_names.append(pname)
            return f"{{{{{pname}}}}}"

        templated = pattern.sub(_replace, value)
        return templated, tuple(bound_names)

    @classmethod
    def bind_mapping(
        cls,
        mapping: Mapping[str, Any],
        params: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Recursively template string values inside a JSON-compatible mapping."""
        out: dict[str, Any] = {}
        for key, val in mapping.items():
            if isinstance(val, str):
                templated, _ = cls.bind_value(val, params)
                out[str(key)] = templated
            elif isinstance(val, Mapping):
                out[str(key)] = cls.bind_mapping(val, params)
            elif isinstance(val, list):
                out[str(key)] = [
                    cls.bind_value(item, params)[0] if isinstance(item, str) else item
                    for item in val
                ]
            else:
                out[str(key)] = val
        return out

    @classmethod
    def substitute(cls, template: str, params: Mapping[str, Any]) -> str:
        """Substitute ``{{param_name}}`` placeholders using concrete ``params``."""
        validated = cls.validate_params(params)

        def _replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in validated:
                raise KeyError(f"Missing required parameter {name!r} for template {template!r}")
            return validated[name]

        return _TEMPLATE_VAR_RE.sub(_replace, template)

    @classmethod
    def substitute_mapping(
        cls,
        mapping: Mapping[str, Any],
        params: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Recursively substitute ``{{param_name}}`` placeholders in a mapping."""
        out: dict[str, Any] = {}
        for key, val in mapping.items():
            if isinstance(val, str):
                out[str(key)] = cls.substitute(val, params)
            elif isinstance(val, Mapping):
                out[str(key)] = cls.substitute_mapping(val, params)
            elif isinstance(val, list):
                out[str(key)] = [
                    cls.substitute(item, params) if isinstance(item, str) else item for item in val
                ]
            else:
                out[str(key)] = val
        return out

    @classmethod
    def redact_secrets(cls, text: str, params: Mapping[str, Any]) -> str:
        """Replace any secret-named parameter values in ``text`` with ``<redacted>``."""
        if not text:
            return text
        secret_vals = sorted(
            {
                str(raw_val)
                for key, raw_val in params.items()
                if cls.is_secret_param(key) and str(raw_val)
            },
            key=len,
            reverse=True,
        )
        if not secret_vals:
            return text
        pattern = re.compile("|".join(re.escape(v) for v in secret_vals))
        return pattern.sub("<redacted>", text)

    @classmethod
    def assert_no_secrets_leaked(
        cls,
        serialized_plan: str,
        params: Mapping[str, Any],
    ) -> None:
        """Raise ValueError if any secret-named parameter value appears in plaintext."""
        for key, raw_val in params.items():
            if not cls.is_secret_param(key):
                continue
            val_str = str(raw_val)
            if val_str and val_str in serialized_plan:
                raise ValueError(
                    f"Secret parameter {key!r} leaked into compiled plan; refusing to persist."
                )


@dataclass(frozen=True)
class CompiledPlan:
    name: str
    source: str
    steps: list[dict[str, str]]
    seal: dict
    schema_version: str = COMPILED_PLAN_SCHEMA

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(asdict(self), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CompiledPlan:
        if data.get("schema_version") != COMPILED_PLAN_SCHEMA:
            raise ValueError("Unsupported plan schema")
        return cls(**data)

    def save(
        self,
        path: str | Path,
        *,
        params_to_audit: Mapping[str, Any] | None = None,
    ) -> Path:
        """Atomically persist this compiled plan to ``path``."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_json(indent=2) + "\n"
        if params_to_audit:
            ParameterBinder.assert_no_secrets_leaked(payload, params_to_audit)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=str(target.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return target

    @classmethod
    def load(cls, path: str | Path) -> CompiledPlan:
        target = Path(path)
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            raise ValueError(f"Compiled plan at {target} must be a JSON object.")
        return cls.from_dict(raw)
