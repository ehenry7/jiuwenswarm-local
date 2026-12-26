# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Configuration of the CodeAgent harness provider."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

DEFAULT_PROMPT_TIMEOUT_S = 900.0
DEFAULT_HANDSHAKE_TIMEOUT_S = 90.0
DEFAULT_EVENT_BUFFER_CAPACITY = 1024


@dataclass(frozen=True)
class CodeAgentHarnessConfig:
    """Provider-owned settings, built from the external-agent config entry."""

    cli_path: str = ""
    cwd: str | None = None
    model: str | None = None
    permission_mode: str = "default"
    env: Mapping[str, str] = field(default_factory=dict)
    event_buffer_capacity: int = DEFAULT_EVENT_BUFFER_CAPACITY
    prompt_timeout_s: float = DEFAULT_PROMPT_TIMEOUT_S
    handshake_timeout_s: float = DEFAULT_HANDSHAKE_TIMEOUT_S
    system_prompt: str | None = None

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> CodeAgentHarnessConfig:
        """Build a config from an untrusted provider mapping.

        Unknown keys are ignored so a config written for another provider can be
        handed in without failing the member start.

        Args:
            raw: Mapping supplied by the host, or ``None`` for defaults.

        Returns:
            A validated configuration.
        """
        if not isinstance(raw, Mapping):
            return cls()

        def _text(*keys: str) -> str | None:
            for key in keys:
                value = raw.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            return None

        env = raw.get("env")
        return cls(
            cli_path=_text("cli_path", "codeagent_path") or "",
            cwd=_text("cwd"),
            model=_text("model"),
            permission_mode=_text("permission_mode") or "default",
            env={str(k): str(v) for k, v in env.items()} if isinstance(env, Mapping) else {},
            event_buffer_capacity=_positive_int(raw.get("event_buffer_capacity"), DEFAULT_EVENT_BUFFER_CAPACITY),
            prompt_timeout_s=_positive_float(raw.get("prompt_timeout_s"), DEFAULT_PROMPT_TIMEOUT_S),
            handshake_timeout_s=_positive_float(raw.get("handshake_timeout_s"), DEFAULT_HANDSHAKE_TIMEOUT_S),
            system_prompt=_text("system_prompt"),
        )


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _positive_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


__all__ = [
    "CodeAgentHarnessConfig",
    "DEFAULT_EVENT_BUFFER_CAPACITY",
    "DEFAULT_HANDSHAKE_TIMEOUT_S",
    "DEFAULT_PROMPT_TIMEOUT_S",
]
