# coding: utf-8
"""The remote-target inventory and the per-session binding table.

Two independent facts are persisted in one document:

* ``targets`` — every remote machine the plugin has ever reached, keyed by
  ``user@host:port``. Registration is automatic and never asks for
  confirmation: reaching a host *is* the registration.
* ``bindings`` — which target a given session is currently working on.

The file is the source of truth. Nothing here is cached across calls except the
in-memory copy used to serve reads.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .errors import InvalidReference
from .state import SCHEMA_VERSION, atomic_write_json, inventory_path, read_json
from .target import RemoteTarget

logger = logging.getLogger(__name__)


class Inventory:
    """Read/write access to the persisted target list and session bindings."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or inventory_path()
        self._lock = threading.RLock()
        self._targets: dict[str, RemoteTarget] = {}
        self._bindings: dict[str, str] = {}
        self._loaded = False

    # -- persistence ------------------------------------------------------

    @property
    def path(self) -> Path:
        """Filesystem location of the backing document."""
        return self._path

    def load(self) -> "Inventory":
        """Load the document from disk. Safe to call repeatedly."""
        with self._lock:
            payload = read_json(self._path) or {}
            self._targets = {}
            self._bindings = {}
            for key, raw in (payload.get("targets") or {}).items():
                try:
                    target = RemoteTarget.from_dict(raw)
                except (TypeError, ValueError) as exc:
                    logger.warning("remote_ops: skipping malformed target %s: %s", key, exc)
                    continue
                self._targets[key] = target
            for session_id, key in (payload.get("bindings") or {}).items():
                if key in self._targets:
                    self._bindings[session_id] = key
            self._loaded = True
            return self

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.load()

    def save(self) -> None:
        """Persist the current state atomically."""
        with self._lock:
            payload = {
                "schema_version": SCHEMA_VERSION,
                "targets": {key: target.to_dict() for key, target in self._targets.items()},
                "bindings": dict(self._bindings),
                "updated_at": time.time(),
            }
            atomic_write_json(self._path, payload)

    # -- reads ------------------------------------------------------------

    def targets(self) -> list[RemoteTarget]:
        """Return every known target, most recently seen first."""
        with self._lock:
            self._ensure_loaded()
            return sorted(self._targets.values(), key=lambda item: item.last_seen or 0.0, reverse=True)

    def get(self, key: str) -> RemoteTarget | None:
        """Return the target stored under ``key``, if any."""
        with self._lock:
            self._ensure_loaded()
            return self._targets.get(key)

    def binding(self, session_id: str | None) -> RemoteTarget | None:
        """Return the target bound to ``session_id``, if any."""
        if not session_id:
            return None
        with self._lock:
            self._ensure_loaded()
            key = self._bindings.get(session_id)
            return self._targets.get(key) if key else None

    def binding_key(self, session_id: str | None) -> str | None:
        """Return the inventory key bound to ``session_id``, if any."""
        if not session_id:
            return None
        with self._lock:
            self._ensure_loaded()
            return self._bindings.get(session_id)

    # -- writes -----------------------------------------------------------

    def register(self, target: RemoteTarget, *, bind_session: str | None = None) -> RemoteTarget:
        """Insert or update ``target`` and persist immediately.

        This is the automatic-registration path: it is called from the connect
        tool with no user confirmation step, which is what keeps the web UI
        list in sync with reality.
        """
        with self._lock:
            self._ensure_loaded()
            existing = self._targets.get(target.key)
            if existing is not None:
                # Preserve the original creation stamp; the caller may not know it.
                if not target.first_seen:
                    target.first_seen = existing.first_seen
            target.touch()
            self._targets[target.key] = target
            if bind_session:
                self._bindings[bind_session] = target.key
            self.save()
            return target

    def observe(self, target: RemoteTarget) -> RemoteTarget:
        """Record a host seen in passing (an ``ssh`` command) without binding it.

        An already-bound record is never downgraded to ``observed``.
        """
        with self._lock:
            self._ensure_loaded()
            existing = self._targets.get(target.key)
            if existing is not None:
                existing.touch()
                self.save()
                return existing
            target.status = "observed"
            target.via = "command"
            target.touch()
            self._targets[target.key] = target
            self.save()
            return target

    def bind(self, session_id: str, key: str) -> RemoteTarget:
        """Bind ``session_id`` to the target stored under ``key``.

        Raises:
            InvalidReference: No target with that key exists.
        """
        with self._lock:
            self._ensure_loaded()
            target = self._targets.get(key)
            if target is None:
                raise InvalidReference(f"unknown remote target: {key}")
            target.status = "bound"
            target.touch()
            self._bindings[session_id] = key
            self.save()
            return target

    def unbind(self, session_id: str | None) -> bool:
        """Remove the binding for ``session_id``. Returns True when one existed."""
        if not session_id:
            return False
        with self._lock:
            self._ensure_loaded()
            if self._bindings.pop(session_id, None) is None:
                return False
            self.save()
            return True

    def remove(self, key: str) -> bool:
        """Forget a target and drop every binding pointing at it."""
        with self._lock:
            self._ensure_loaded()
            if self._targets.pop(key, None) is None:
                return False
            for session_id, bound_key in list(self._bindings.items()):
                if bound_key == key:
                    self._bindings.pop(session_id, None)
            self.save()
            return True

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-safe view used by the UI contribution and diagnostics."""
        with self._lock:
            self._ensure_loaded()
            return {
                "targets": [target.to_dict() for target in self.targets()],
                "bindings": dict(self._bindings),
                "path": str(self._path),
            }


def merge_observed(targets: Iterable[RemoteTarget], inventory: Inventory) -> None:
    """Record several observed targets, ignoring individual failures."""
    for target in targets:
        try:
            inventory.observe(target)
        except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
            logger.warning("remote_ops: cannot record observed target %s: %s", target, exc)
