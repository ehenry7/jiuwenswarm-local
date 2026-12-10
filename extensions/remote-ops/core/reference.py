# coding: utf-8
"""Parsing of remote host references.

The agent (and the user) types things such as ``deploy@10.20.30.40``,
``deploy@host:2222``, ``ssh://deploy@host:2222`` or a bare ``host``. All of
them normalise into a :class:`HostRef`.
"""

from __future__ import annotations

import getpass
import re
from dataclasses import dataclass

from .errors import InvalidReference

DEFAULT_PORT = 22

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://")
_PORT_RE = re.compile(r"^[0-9]+$")


@dataclass(frozen=True)
class HostRef:
    """A parsed ``user@host:port`` triple."""

    user: str
    host: str
    port: int = DEFAULT_PORT

    @property
    def endpoint(self) -> str:
        """Return the canonical ``user@host:port`` key used in the inventory."""
        return f"{self.user}@{self.host}:{self.port}"


def default_user() -> str:
    """Return the local account name, used when a reference omits the user."""
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - getuser can fail in exotic environments
        return "root"


def parse_reference(raw: str, *, default_port: int = DEFAULT_PORT, user: str | None = None) -> HostRef:
    """Parse ``raw`` into a :class:`HostRef`.

    Args:
        raw: Reference text. Accepts an optional URI scheme, an optional
            ``user@`` part and an optional ``:port`` suffix. IPv6 literals may
            be bracketed (``user@[::1]:22``).
        default_port: Port used when the reference omits one.
        user: User used when the reference omits one. Defaults to the local
            account name.

    Returns:
        The parsed reference, with ``port`` validated.

    Raises:
        InvalidReference: The reference is empty, has no host, or carries a
            port that is not an integer in ``1..65535``.
    """
    text = (raw or "").strip()
    if not text:
        raise InvalidReference("remote reference is empty; expected user@host[:port]")

    text = _SCHEME_RE.sub("", text)
    text = text.rstrip("/")

    # Split the optional ``user@`` prefix first so an IPv6 host can be bracketed.
    resolved_user = user or default_user()
    if "@" in text:
        head, text = text.rsplit("@", 1)
        if head:
            resolved_user = head

    host_part = text
    port_text: str | None = None

    if text.startswith("["):
        closing = text.find("]")
        if closing < 0:
            raise InvalidReference(f"unterminated IPv6 literal in reference: {raw!r}")
        host_part = text[: closing + 1]
        remainder = text[closing + 1 :]
        if remainder.startswith(":"):
            port_text = remainder[1:]
        elif remainder:
            raise InvalidReference(f"unexpected text after IPv6 literal: {raw!r}")
    else:
        # A single colon separates host and port; a bare IPv6 address without
        # brackets is ambiguous, so treat more than one colon as "no port".
        if text.count(":") == 1:
            host_part, port_text = text.split(":", 1)

    host_part = host_part.strip()
    if not host_part:
        raise InvalidReference(f"reference has no host: {raw!r}")
    if not resolved_user.strip():
        raise InvalidReference(f"reference has no user: {raw!r}")

    port = default_port
    if port_text is not None and port_text != "":
        if not _PORT_RE.match(port_text):
            raise InvalidReference(f"port must be an integer: {port_text!r}")
        port = int(port_text)
        if not 1 <= port <= 65535:
            raise InvalidReference(f"port out of range 1..65535: {port}")

    return HostRef(user=resolved_user.strip(), host=host_part, port=port)
