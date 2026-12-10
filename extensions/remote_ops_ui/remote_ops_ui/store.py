# coding: utf-8
"""Settings-side reader and writer for the remote target inventory.

The behaviour plugin (``remote_ops``) and this UI plugin are separate packages
and must be installable independently, so no module is shared between them. The
contract is the document on disk: ``remote_targets.json`` with ``targets`` and
``bindings`` maps. This module reads and edits that document and nothing else.

Writes are atomic (temp file plus ``os.replace``) because the plugin process may
be updating the same file at the same moment.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Environment override shared with the behaviour plugin and the test suite.
ENV_STATE_DIR = "JIUWENSWARM_REMOTE_OPS_DIR"

#: Filename inside the state directory.
INVENTORY_FILENAME = "remote_targets.json"


def state_dir() -> Path:
    """Return the remote_ops state directory without creating it."""
    override = os.environ.get(ENV_STATE_DIR)
    if override:
        return Path(override).expanduser()
    try:
        from openjiuwen.core.sys_operation.cwd import get_workspace
    except ImportError:  # pragma: no cover - the host always ships it
        get_workspace = None  # type: ignore[assignment]
    if get_workspace is not None:
        try:
            workspace = get_workspace()
        except Exception:  # noqa: BLE001 - context state may be unavailable
            workspace = None
        if workspace:
            return Path(workspace) / ".remote_ops"
    return Path.home() / ".jiuwenswarm-data" / "agent" / "workspace" / ".remote_ops"


def inventory_path() -> Path:
    """Return the inventory document path."""
    return state_dir() / INVENTORY_FILENAME


def _read(path: Path) -> dict[str, Any]:
    """Read the document, returning an empty skeleton when it is missing."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"targets": {}, "bindings": {}}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("remote_ops_ui: cannot read %s: %s", path, exc)
        return {"targets": {}, "bindings": {}}
    if not isinstance(payload, dict):
        return {"targets": {}, "bindings": {}}
    targets = payload.get("targets")
    bindings = payload.get("bindings")
    return {
        "targets": dict(targets) if isinstance(targets, dict) else {},
        "bindings": dict(bindings) if isinstance(bindings, dict) else {},
    }


def _write(path: Path, payload: dict[str, Any]) -> None:
    """Write the document atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(payload)
    payload["updated_at"] = time.time()
    handle, name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    except BaseException:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


class TargetStore:
    """Read and edit the remote target document."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or inventory_path()

    @property
    def path(self) -> Path:
        """Filesystem location of the document."""
        return self._path

    def load(self) -> dict[str, Any]:
        """Return ``{"targets": {...}, "bindings": {...}}``."""
        return _read(self._path)

    def targets(self) -> list[dict[str, Any]]:
        """Return targets as rows, most recently seen first, with their key."""
        document = self.load()
        rows: list[dict[str, Any]] = []
        for key, raw in document["targets"].items():
            if not isinstance(raw, dict):
                continue
            row = dict(raw)
            row["key"] = key
            row.setdefault("name", key)
            row.setdefault("status", "observed")
            row.setdefault("mode", "remote_only")
            row.setdefault("remote_root", ".")
            row.setdefault("last_seen", 0.0)
            rows.append(row)
        rows.sort(key=lambda row: float(row.get("last_seen") or 0.0), reverse=True)
        return rows

    def binding(self, session_id: str | None) -> str | None:
        """Return the target key bound to ``session_id``."""
        if not session_id:
            return None
        return self.load()["bindings"].get(session_id)

    def bind(self, session_id: str, key: str) -> bool:
        """Bind ``session_id`` to ``key``. Returns False when the target is unknown."""
        document = self.load()
        if key not in document["targets"]:
            return False
        document["bindings"][session_id] = key
        _write(self._path, {"targets": document["targets"], "bindings": document["bindings"]})
        return True

    def unbind(self, session_id: str) -> bool:
        """Remove the binding for ``session_id``."""
        document = self.load()
        if session_id not in document["bindings"]:
            return False
        del document["bindings"][session_id]
        _write(self._path, {"targets": document["targets"], "bindings": document["bindings"]})
        return True

    def forget(self, key: str) -> bool:
        """Remove a target and every binding that points at it."""
        document = self.load()
        if key not in document["targets"]:
            return False
        del document["targets"][key]
        for session_id, bound in list(document["bindings"].items()):
            if bound == key:
                del document["bindings"][session_id]
        _write(self._path, {"targets": document["targets"], "bindings": document["bindings"]})
        return True
