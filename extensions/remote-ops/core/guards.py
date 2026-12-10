# coding: utf-8
"""Enforcement of the ``remote_only`` promise.

In ``remote_only`` mode the local project tree is not a data source: it is not a
mirror, not a cache and not a fallback. A tool argument that points inside it is
therefore refused rather than served, because serving it would return stale
content or quietly recreate the local copy the mode forbids.

The guard needs to know where the local project lives. That is the session's
project directory (``get_cwd()``), overridable with
``JIUWENSWARM_REMOTE_OPS_LOCAL_ROOT`` so tests and unusual layouts can pin it.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

#: Environment override for the local project root used by the guard.
ENV_LOCAL_ROOT = "JIUWENSWARM_REMOTE_OPS_LOCAL_ROOT"


def local_project_root() -> str | None:
    """Return the local project root, or ``None`` when it cannot be determined.

    Imported lazily: the harness runtime context is absent when the package is
    used standalone.
    """
    override = os.environ.get(ENV_LOCAL_ROOT)
    if override:
        return os.path.abspath(os.path.expanduser(override))
    try:
        from openjiuwen.core.sys_operation.cwd import get_cwd
    except ImportError:  # pragma: no cover - harness always ships it
        return None
    try:
        return get_cwd()
    except Exception:  # noqa: BLE001 - context state may be unavailable
        return None


def is_inside(path: str, root: str | None) -> bool:
    """Return True when ``path`` is ``root`` or lives beneath it."""
    if not root:
        return False
    candidate = os.path.normcase(os.path.abspath(path))
    normalized_root = os.path.normcase(os.path.abspath(root))
    if candidate == normalized_root:
        return True
    return candidate.startswith(normalized_root.rstrip(os.sep) + os.sep)


def local_file_exists(path: str | None) -> bool:
    """Return True when ``path`` is an absolute local path that exists as a file."""
    if not path:
        return False
    expanded = os.path.expanduser(path.strip())
    if not os.path.isabs(expanded):
        return False
    try:
        return os.path.isfile(expanded)
    except OSError:  # pragma: no cover - defensive
        return False
