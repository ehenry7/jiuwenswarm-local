# coding: utf-8
"""Password storage for remote targets.

Passwords are never written into the inventory. When the host application is
available the plugin reuses its encrypted credential store
(``jiuwenswarm.server.runtime.mcp.credential.CredentialStore``), which encrypts
at rest with a machine-derived key. When that store cannot be used — a
standalone import, a read-only workspace, an explicit opt-out — the password is
kept in memory for the life of the process and the inventory records no
reference, so nothing is silently persisted in the clear.
"""

from __future__ import annotations

import hashlib
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

#: Set to any non-empty value to keep passwords out of the on-disk store.
ENV_DISABLE = "JIUWENSWARM_REMOTE_OPS_NO_VAULT"

#: Field name inside the credential document.
PASSWORD_FIELD = "password"


def credential_name(key: str) -> str:
    """Return a filesystem-safe credential document name for a target key."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"remote_ops-{digest}"


class CredentialVault:
    """Thin adapter over the host credential store with a memory fallback."""

    def __init__(self, store: Any | None = None, *, disabled: bool | None = None) -> None:
        self._store = store
        self._resolved = store is not None
        self._memory: dict[str, str] = {}
        self._disabled = bool(os.environ.get(ENV_DISABLE)) if disabled is None else disabled

    @property
    def persistent(self) -> bool:
        """True when passwords are being written to the encrypted store."""
        return self._store is not None

    def _backend(self) -> Any | None:
        """Return the credential store, creating it on first use."""
        if self._resolved:
            return self._store
        self._resolved = True
        if self._disabled:
            return None
        try:
            from jiuwenswarm.server.runtime.mcp.credential import CredentialStore

            self._store = CredentialStore()
        except Exception as exc:  # noqa: BLE001 - the host store is optional
            logger.debug("remote_ops: credential store unavailable: %s", exc)
            self._store = None
        return self._store

    def save(self, key: str, password: str) -> str | None:
        """Store ``password`` and return a reference, or ``None`` when memory-only."""
        if not password:
            return None
        self._memory[key] = password
        store = self._backend()
        if store is None:
            return None
        name = credential_name(key)
        try:
            store.save_token(name, PASSWORD_FIELD, password)
        except Exception as exc:  # noqa: BLE001 - never fail a connection over storage
            logger.warning("remote_ops: cannot persist password for %s: %s", key, exc)
            return None
        return name

    def load(self, key: str, reference: str | None = None) -> str | None:
        """Return the stored password for ``key``, if any."""
        cached = self._memory.get(key)
        if cached:
            return cached
        store = self._backend()
        if store is None:
            return None
        try:
            value = store.get_token(reference or credential_name(key), PASSWORD_FIELD)
        except Exception as exc:  # noqa: BLE001 - a broken store is not an error here
            logger.debug("remote_ops: cannot read password for %s: %s", key, exc)
            return None
        if value:
            self._memory[key] = value
        return value

    def forget(self, key: str, reference: str | None = None) -> bool:
        """Remove the stored password. Returns True when one existed."""
        remembered = self._memory.pop(key, None) is not None
        store = self._backend()
        if store is None:
            return remembered
        try:
            store.delete_mcp(reference or credential_name(key))
        except Exception as exc:  # noqa: BLE001 - best effort
            logger.debug("remote_ops: cannot delete password for %s: %s", key, exc)
            return remembered
        return True


_VAULT: CredentialVault | None = None


def get_vault() -> CredentialVault:
    """Return the process-wide vault."""
    global _VAULT
    if _VAULT is None:
        _VAULT = CredentialVault()
    return _VAULT


def set_vault(vault: CredentialVault | None) -> None:
    """Replace the process-wide vault. Used by tests."""
    global _VAULT
    _VAULT = vault


def reset_vault() -> None:
    """Drop the cached vault."""
    global _VAULT
    _VAULT = None
