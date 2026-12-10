# coding: utf-8
"""Where the plugin persists its state, and how it writes it safely.

State lives under the agent workspace so it survives restarts and stays out of
the project tree. ``JIUWENSWARM_REMOTE_OPS_DIR`` overrides the location, which
is what the test suite uses to isolate runs.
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

#: Environment override for the state directory.
ENV_STATE_DIR = "JIUWENSWARM_REMOTE_OPS_DIR"

#: Filename of the inventory document inside the state directory.
INVENTORY_FILENAME = "remote_targets.json"

#: Bumped when the on-disk document shape changes incompatibly.
SCHEMA_VERSION = 1


def agent_workspace() -> Path | None:
    """Return the current agent workspace, or ``None`` when unset.

    Imported lazily: the module is part of the harness runtime, which is absent
    when the package is imported by a standalone tool or test.
    """
    try:
        from openjiuwen.core.sys_operation.cwd import get_workspace
    except ImportError:  # pragma: no cover - harness always ships it
        return None
    try:
        workspace = get_workspace()
    except Exception:  # noqa: BLE001 - context state may be unavailable
        return None
    return Path(workspace) if workspace else None


def default_state_dir() -> Path:
    """Resolve the state directory without creating it."""
    override = os.environ.get(ENV_STATE_DIR)
    if override:
        return Path(override).expanduser()
    workspace = agent_workspace()
    if workspace is not None:
        return workspace / ".remote_ops"
    return Path.home() / ".jiuwenswarm-data" / "agent" / "workspace" / ".remote_ops"


def inventory_path(state_dir: Path | None = None) -> Path:
    """Return the inventory document path for ``state_dir``."""
    base = state_dir or default_state_dir()
    return base / INVENTORY_FILENAME


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write ``payload`` to ``path`` atomically.

    A temp file in the same directory plus :func:`os.replace` guarantees the
    reader never observes a half-written document.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def read_json(path: Path) -> dict[str, Any] | None:
    """Read ``path`` as JSON.

    Returns ``None`` when the file is missing. A corrupt document is moved
    aside (``<name>.corrupt-<ts>``) so the plugin can start clean instead of
    failing every session.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("remote_ops: cannot read %s: %s", path, exc)
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        backup = path.with_suffix(path.suffix + f".corrupt-{int(time.time())}")
        try:
            os.replace(path, backup)
        except OSError:
            pass
        logger.warning("remote_ops: %s was corrupt and has been moved to %s", path, backup)
        return None
    if not isinstance(payload, dict):
        logger.warning("remote_ops: %s does not contain a JSON object", path)
        return None
    return payload
