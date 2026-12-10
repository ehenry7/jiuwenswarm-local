# coding: utf-8
"""The value a tool handler returns to the rail.

Three shapes are possible, and the rail needs to tell them apart:

* substitute — the handler produced the result itself (``text``),
* rewrite — the original tool must still run, but on a different argument set
  (``rewrite`` plus ``cleanup`` paths to delete afterwards),
* failure — ``ok=False`` with a prefixed message.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Prefixes used in model-facing failure text, so the cause is greppable.
BLOCKED = "[REMOTE_SAFETY]"
TIMEOUT = "[REMOTE_TIMEOUT]"
UNREACHABLE = "[REMOTE_UNAVAILABLE]"
ERROR = "[REMOTE_ERROR]"
FORBIDDEN = "[REMOTE_ONLY]"


@dataclass
class ToolOutcome:
    """What a handler decided to do with the pending tool call."""

    ok: bool
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    rewrite: dict[str, Any] | None = None
    cleanup: list[str] = field(default_factory=list)

    @property
    def substitutes(self) -> bool:
        """True when the pending tool call must be skipped entirely."""
        return self.rewrite is None

    @classmethod
    def failure(cls, prefix: str, message: str, **data: Any) -> "ToolOutcome":
        """Build a failed outcome with a stable prefix."""
        payload = dict(data)
        payload.setdefault("content", f"{prefix} {message}")
        return cls(ok=False, text=f"{prefix} {message}", data=payload)

    @classmethod
    def success(cls, text: str, **data: Any) -> "ToolOutcome":
        """Build a successful substituted outcome."""
        payload = dict(data)
        payload.setdefault("content", text)
        return cls(ok=True, text=text, data=payload)
