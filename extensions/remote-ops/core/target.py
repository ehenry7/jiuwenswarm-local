# coding: utf-8
"""The remote target record persisted in the inventory.

A target is the durable description of one remote machine plus the binding
policy for sessions that use it. Credentials are never stored here: only a
filesystem key path or an opaque credential reference.
"""

from __future__ import annotations

import posixpath
import re
import time
from dataclasses import dataclass, field
from typing import Any

MODES = ("remote_only", "mirror")
STATUSES = ("bound", "observed")
VIA = ("connect", "command", "ui")
HOST_KEY_POLICIES = ("strict", "trust")

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slug(text: str) -> str:
    """Return a lowercase, dash-separated slug of ``text``."""
    return _SLUG_RE.sub("-", text.strip().lower()).strip("-")


def normalize_remote_root(root: str) -> str:
    """Return ``root`` as a POSIX path without a trailing slash.

    ``""`` and ``"."`` both mean "the login directory" and stay ``"."`` so the
    remote side resolves them relative to ``$HOME``.
    """
    text = (root or "").strip()
    if not text or text == ".":
        return "."
    if text.startswith("~"):
        return text.rstrip("/") or "~"
    return posixpath.normpath(text)


@dataclass
class RemoteTarget:
    """One remote machine plus its binding policy."""

    user: str
    host: str
    port: int = 22
    remote_root: str = "."
    name: str = ""
    key_path: str | None = None
    credential_ref: str | None = None
    host_key_policy: str = "strict"
    mode: str = "remote_only"
    status: str = "bound"
    via: str = "connect"
    first_seen: float = 0.0
    last_seen: float = 0.0
    capabilities: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.user = (self.user or "").strip()
        self.host = (self.host or "").strip()
        if not self.user or not self.host:
            raise ValueError("remote target requires both user and host")
        self.remote_root = normalize_remote_root(self.remote_root)
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, got {self.mode!r}")
        if self.status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}, got {self.status!r}")
        if self.via not in VIA:
            raise ValueError(f"via must be one of {VIA}, got {self.via!r}")
        if self.host_key_policy not in HOST_KEY_POLICIES:
            raise ValueError(f"host_key_policy must be one of {HOST_KEY_POLICIES}, got {self.host_key_policy!r}")
        if not self.name:
            self.name = _slug(f"{self.user}-{self.host}") or "remote"

    # -- identity ---------------------------------------------------------

    @property
    def key(self) -> str:
        """Stable inventory key: ``user@host:port``."""
        return f"{self.user}@{self.host}:{self.port}"

    @property
    def display(self) -> str:
        """Human label used in prompts and the web UI."""
        return self.name or self.key

    @property
    def is_remote_only(self) -> bool:
        """True when local copies of project files are forbidden."""
        return self.mode == "remote_only"

    def touch(self, *, now: float | None = None) -> None:
        """Refresh ``last_seen`` and record ``first_seen`` on first contact."""
        stamp = time.time() if now is None else now
        if not self.first_seen:
            self.first_seen = stamp
        self.last_seen = stamp

    # -- serialization ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable view of this target."""
        return {
            "user": self.user,
            "host": self.host,
            "port": self.port,
            "remote_root": self.remote_root,
            "name": self.name,
            "key_path": self.key_path,
            "credential_ref": self.credential_ref,
            "host_key_policy": self.host_key_policy,
            "mode": self.mode,
            "status": self.status,
            "via": self.via,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "capabilities": dict(self.capabilities),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "RemoteTarget":
        """Rebuild a target from :meth:`to_dict` output, ignoring unknown keys."""
        known = {
            "user",
            "host",
            "port",
            "remote_root",
            "name",
            "key_path",
            "credential_ref",
            "host_key_policy",
            "mode",
            "status",
            "via",
            "first_seen",
            "last_seen",
            "capabilities",
        }
        data = {key: value for key, value in payload.items() if key in known}
        return cls(**data)
