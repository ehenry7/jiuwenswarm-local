# coding: utf-8
"""Exception types used across the plugin.

Every failure the agent can recover from is expressed as a subclass of
:class:`RemoteOpsError` so tools and rails can turn it into a structured
result instead of leaking a traceback.
"""

from __future__ import annotations


class RemoteOpsError(Exception):
    """Base class for every recoverable remote-ops failure."""


class InvalidReference(RemoteOpsError):
    """A ``user@host:port`` reference could not be parsed."""


class ConnectionFailed(RemoteOpsError):
    """The transport could not be established or was lost."""


class RemoteTimeout(RemoteOpsError):
    """A remote command exceeded its deadline."""


class NotBound(RemoteOpsError):
    """No remote target is bound to this session."""


class RemoteOnlyViolation(RemoteOpsError):
    """A local path was requested while the session is in ``remote_only`` mode."""


class TransportError(RemoteOpsError):
    """The transport reported a failure that is not a normal command failure."""


class RemotePathError(RemoteOpsError):
    """A remote filesystem operation failed.

    Attributes:
        not_found: True when the failure was "no such file or directory", which
            callers treat differently from a permission or protocol error.
    """

    def __init__(self, message: str, *, not_found: bool = False) -> None:
        super().__init__(message)
        self.not_found = not_found
