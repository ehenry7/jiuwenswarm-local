# coding: utf-8
"""Short-lived local staging for content a local tool must physically open.

Some tools cannot work over a transport: image and PDF readers need bytes on
disk, and file delivery needs a real path. Remote-only mode still forbids
*persistent* local copies, so those bytes are staged in a per-process temp
directory, used once, and deleted by the rail's ``after_tool_call`` cleanup.

A stale sweep protects against the case where the process dies between staging
and cleanup: anything older than :data:`MAX_STAGE_AGE` is removed on the next
staging call, and the whole directory is removed at interpreter exit.
"""

from __future__ import annotations

import atexit
import logging
import os
import posixpath
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from .transport import Transport

logger = logging.getLogger(__name__)

#: Prefix of the staging directory (pid-suffixed so processes never collide).
TEMP_PREFIX = "jiuwenswarm-remote-ops"

#: Staged files older than this are considered abandoned.
MAX_STAGE_AGE = 3600.0


def temp_root() -> Path:
    """Return (and create) this process's staging directory."""
    root = Path(tempfile.gettempdir()) / f"{TEMP_PREFIX}-{os.getpid()}"
    root.mkdir(parents=True, exist_ok=True)
    return root


async def materialize(transport: Transport, remote_path: str) -> Path:
    """Download ``remote_path`` into the staging directory.

    Returns:
        The local path holding the same bytes. The caller must pass it to
        :func:`discard` once the tool has finished with it.

    Raises:
        RemoteOpsError: The download failed.
    """
    sweep_stale()
    data = await transport.read_bytes(remote_path)
    name = posixpath.basename(remote_path) or "download"
    local = temp_root() / f"{uuid.uuid4().hex[:8]}-{name}"
    local.write_bytes(data)
    return local


def discard(paths: list[str] | None) -> list[str]:
    """Delete staged files, returning the paths that could not be removed."""
    failures: list[str] = []
    for raw in paths or []:
        if not raw:
            continue
        path = Path(raw)
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            logger.warning("remote_ops: cannot remove staged file %s: %s", path, exc)
            failures.append(str(path))
    return failures


def sweep_stale(max_age: float = MAX_STAGE_AGE, *, now: float | None = None) -> int:
    """Delete staged files older than ``max_age`` seconds.

    Returns:
        The number of files removed.
    """
    root = temp_root()
    cutoff = (time.time() if now is None else now) - max_age
    removed = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.stat().st_mtime >= cutoff:
                continue
            entry.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def sweep() -> int:
    """Remove this process's staging directory. Returns 1 when it is gone."""
    root = temp_root()
    try:
        shutil.rmtree(root)
        return 1
    except FileNotFoundError:
        return 1
    except OSError as exc:
        logger.warning("remote_ops: cannot sweep %s: %s", root, exc)
        return 0


atexit.register(sweep)
