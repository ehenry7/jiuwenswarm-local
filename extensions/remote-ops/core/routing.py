# coding: utf-8
"""Two-lane command routing.

In a bound session almost everything belongs on the target. The exception is
the agent's own machinery: skill and plugin scripts live in the local agent
workspace and only exist there, so invoking them remotely would fail with
"no such file". Those commands are routed to the local lane.

Two ways to choose the local lane, both explicit and predictable:

* the command starts with the ``@local`` marker, which is stripped before the
  local shell sees it, or
* the script being executed is an absolute path inside one of the agent-local
  roots (the workspace's ``skills``/``plugins``/``mcp``/``memory``/``todo``
  directories, plus any root from ``JIUWENSWARM_REMOTE_OPS_LOCAL_PATHS``).

Everything else — including every relative path, because relative means
"relative to the remote working directory" — stays on the target. Ambiguity
resolves to remote so that a missing local file can never silently shadow the
project.
"""

from __future__ import annotations

import logging
import os
import posixpath
import re
from dataclasses import dataclass

from .guards import is_inside
from .state import agent_workspace

logger = logging.getLogger(__name__)

#: Marker that forces the local lane and is stripped before execution.
LOCAL_PREFIX = "@local"

#: Lane names.
LANE_LOCAL = "local"
LANE_REMOTE = "remote"

#: Environment override with extra local-lane roots (``os.pathsep`` separated).
ENV_LOCAL_PATHS = "JIUWENSWARM_REMOTE_OPS_LOCAL_PATHS"

#: Workspace subdirectories that only exist locally.
DEFAULT_LOCAL_SUBDIRS = ("skills", "plugins", "mcp", "memory", "todo")

#: Interpreters and shells whose first non-option argument is the real script.
WRAPPERS = frozenset(
    {
        "bash",
        "sh",
        "zsh",
        "dash",
        "python",
        "python3",
        "py",
        "node",
        "uv",
        "uvx",
        "pip",
        "pip3",
        "pwsh",
        "powershell",
    }
)

_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

#: Quote-aware tokenizer. ``shlex`` is deliberately avoided: in POSIX mode it
#: eats backslashes, which turns ``C:\path\run.py`` into ``C:pathrun.py``.
_TOKEN = re.compile(r'"([^"]*)"|\'([^\']*)\'|(\S+)')


def tokenize(command: str) -> list[str]:
    """Split ``command`` into words, honouring quotes and keeping backslashes."""
    words: list[str] = []
    for match in _TOKEN.finditer(command or ""):
        quoted, single, bare = match.group(1), match.group(2), match.group(3)
        words.append(quoted if quoted is not None else single if single is not None else bare)
    return [word for word in words if word != ""]


@dataclass(frozen=True)
class Route:
    """Where a shell command should run."""

    lane: str
    command: str
    reason: str = ""

    @property
    def is_local(self) -> bool:
        """True when the command must run on the local machine."""
        return self.lane == LANE_LOCAL


def local_roots(
    *,
    workspace: str | os.PathLike[str] | None = None,
    extra: tuple[str, ...] | list[str] = (),
) -> tuple[str, ...]:
    """Return every directory whose scripts must run locally."""
    roots: list[str] = []
    base = os.fspath(workspace) if workspace is not None else None
    if base is None:
        found = agent_workspace()
        base = str(found) if found is not None else None
    if base:
        roots.extend(os.path.join(base, name) for name in DEFAULT_LOCAL_SUBDIRS)
    roots.extend(extra)
    override = os.environ.get(ENV_LOCAL_PATHS)
    if override:
        roots.extend(part for part in override.split(os.pathsep) if part)
    cleaned: list[str] = []
    for root in roots:
        expanded = os.path.abspath(os.path.expanduser(str(root)))
        if expanded not in cleaned:
            cleaned.append(expanded)
    return tuple(cleaned)


def script_token(tokens: list[str]) -> str | None:
    """Return the token naming the executed script, if there is one."""
    index = 0
    count = len(tokens)
    while index < count and _ASSIGNMENT.match(tokens[index]):
        index += 1
    if index >= count:
        return None
    first = tokens[index]
    if posixpath.basename(first) in WRAPPERS:
        index += 1
        while index < count and tokens[index].startswith("-"):
            index += 1
        if index >= count:
            return None
        return tokens[index]
    return first


def is_local_script(path: str | None, roots: tuple[str, ...] | list[str]) -> bool:
    """True when ``path`` is an absolute path inside one of ``roots``."""
    if not path or not roots:
        return False
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        return False
    target = os.path.abspath(expanded)
    return any(is_inside(target, root) for root in roots)


def strip_local_prefix(command: str) -> str | None:
    """Return the command without ``@local``, or ``None`` when absent."""
    text = (command or "").lstrip()
    if text == LOCAL_PREFIX:
        return ""
    if text.startswith(LOCAL_PREFIX) and text[len(LOCAL_PREFIX) : len(LOCAL_PREFIX) + 1] in (" ", "\t", "\n"):
        return text[len(LOCAL_PREFIX) :].lstrip()
    return None


def route_command(
    command: str,
    *,
    workspace: str | os.PathLike[str] | None = None,
    extra_roots: tuple[str, ...] | list[str] = (),
) -> Route:
    """Decide whether ``command`` runs locally or on the target."""
    text = (command or "").strip()
    if not text:
        return Route(LANE_REMOTE, command, "empty command")

    stripped = strip_local_prefix(text)
    if stripped is not None:
        return Route(LANE_LOCAL, stripped, "explicit @local prefix")

    tokens = tokenize(text)
    if not tokens:
        return Route(LANE_REMOTE, command, "empty command")

    candidate = script_token(tokens)
    roots = local_roots(workspace=workspace, extra=extra_roots)
    if is_local_script(candidate, roots):
        return Route(LANE_LOCAL, text, f"{candidate} is an agent-local script")
    return Route(LANE_REMOTE, text)
