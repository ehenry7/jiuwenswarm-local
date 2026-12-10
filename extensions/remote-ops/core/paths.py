# coding: utf-8
"""Path resolution between the local workspace and the remote target.

Tool arguments arrive as either relative paths (resolved against whatever
directory the session is working in) or absolute paths. In ``remote_only`` mode
an absolute path that points at the *local* project tree is a mistake, not a
fallback: it must be rejected loudly rather than silently served from disk.
"""

from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass

REMOTE = "remote"
LOCAL = "local"


@dataclass(frozen=True)
class PathPlan:
    """Where a tool argument actually points."""

    kind: str
    path: str
    reason: str = ""

    @property
    def is_remote(self) -> bool:
        """True when the path lives on the target."""
        return self.kind == REMOTE


def expand_remote_home(path: str, home: str | None) -> str:
    """Expand a leading ``~`` using the target's home directory."""
    if not path.startswith("~") or not home:
        return path
    if path == "~":
        return home
    if path.startswith("~/"):
        return posixpath.join(home, path[2:])
    return path


def resolve_remote_path(
    raw: str | None,
    *,
    remote_root: str,
    cwd: str | None = None,
    home: str | None = None,
) -> str:
    """Resolve a tool path argument to an absolute POSIX path on the target.

    Args:
        raw: The argument as the model supplied it. ``None``, ``""`` and ``"."``
            mean the current remote working directory.
        remote_root: The session's remote project root.
        cwd: The session's tracked remote cwd; falls back to ``remote_root``.
        home: The target's home directory, used to expand ``~``.

    Returns:
        An absolute path on the target.
    """
    base = cwd or remote_root or "."
    text = (raw or "").strip()
    if not text or text == ".":
        return posixpath.normpath(base)
    text = expand_remote_home(text, home)
    if text.startswith("/"):
        return posixpath.normpath(text)
    if base in ("", "."):
        return posixpath.normpath(text)
    return posixpath.normpath(posixpath.join(base, text))


def _norm_local(path: str) -> str:
    """Normalise a local path for comparison, case-insensitively on Windows."""
    expanded = os.path.abspath(os.path.expanduser(path))
    return os.path.normcase(expanded) if os.name == "nt" else expanded


def is_local_path(raw: str | None, *, local_root: str | None) -> bool:
    """Return True when ``raw`` is an absolute path inside the local project root."""
    if not raw or not local_root:
        return False
    text = os.path.expanduser(raw.strip())
    if not os.path.isabs(text):
        return False
    root = _norm_local(local_root)
    candidate = _norm_local(text)
    if candidate == root:
        return True
    return candidate.startswith(root.rstrip(os.sep) + os.sep)


def classify(
    raw: str | None,
    *,
    remote_root: str,
    cwd: str | None = None,
    home: str | None = None,
    local_root: str | None = None,
    mode: str = "remote_only",
) -> PathPlan:
    """Decide whether a path argument is remote, local, or forbidden.

    In ``remote_only`` mode a path that resolves inside the local project root
    is a violation: the project is not mirrored, so serving it from disk would
    return stale content or silently create a local copy.
    """
    if mode == "remote_only" and is_local_path(raw, local_root=local_root):
        return PathPlan(
            kind="forbidden",
            path=str(raw),
            reason=(
                "this path is inside the local project tree, which does not hold a copy "
                "of the project in remote_only mode"
            ),
        )
    return PathPlan(
        kind=REMOTE,
        path=resolve_remote_path(raw, remote_root=remote_root, cwd=cwd, home=home),
    )


def relative_to_root(path: str, root: str) -> str:
    """Return ``path`` relative to ``root`` when it is inside it, else ``path``."""
    if not root or root in ("", "."):
        return path
    try:
        common = posixpath.commonpath([path, root])
    except ValueError:
        return path
    if common != posixpath.normpath(root):
        return path
    return posixpath.relpath(path, root)
