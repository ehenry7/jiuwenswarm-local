# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Runtime discovery of locally installed ACP-capable coding agents.

The ACP feature is otherwise opt-in: ``acp_agents`` in ``config.yaml`` gates the
``acp_chat`` tool and supplies the subprocess command. Requiring every user to
hand-write that entry hides an already-installed agent, so a detected CodeAgent
CLI is injected into the in-memory config as the ``codeagent`` profile.

The injection happens on every ``get_config`` read, so it stays a runtime-only
view: ``get_config_raw`` (used for writes) never sees it and the user's
``config.yaml`` is left untouched. An explicit ``acp_agents.codeagent`` entry
always wins, and ``acp_autodetect: false`` (or
``JIUWENSWARM_ACP_AUTODETECT=0``) disables discovery.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CODEAGENT_PROFILE = "codeagent"
"""Profile key the detected CodeAgent CLI is published under."""

CODEAGENT_ARGS: tuple[str, ...] = ("--acp",)
"""Arguments that put CodeAgent CLI into ACP stdio mode."""

AUTODETECT_ENV = "JIUWENSWARM_ACP_AUTODETECT"
"""Environment switch; any of the falsey spellings disables discovery."""

AUTODETECT_CONFIG_KEY = "acp_autodetect"
"""Top-level config switch; an explicit ``false`` disables discovery."""

_FALSEY = frozenset({"0", "false", "no", "off", "disable", "disabled"})

_POSIX_INSTALL_PATHS: tuple[str, ...] = (
    "/opt/CodeAgentCLI/codeagent",
    "/opt/codeagent-cli/codeagent",
    "/usr/local/bin/codeagent",
)


def _windows_install_paths() -> tuple[Path, ...]:
    """Default CodeAgent CLI locations used by the Windows installer."""
    roots: list[Path] = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env_name)
        if root:
            roots.append(Path(root) / "CodeAgentCLI")
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.append(Path(local_app_data) / "Programs" / "CodeAgentCLI")
    return tuple(root / "codeagent.bat" for root in roots)


def _windows_path_command(name: str) -> str | None:
    """Resolve *name* on PATH, preferring a wrapper that can actually be spawned.

    The Windows install ships an extensionless ``codeagent`` bash shim next to
    ``codeagent.bat``. ``CreateProcess`` cannot execute the shim, and the shim is
    the one carrying the CA and proxy environment, so a ``.bat``/``.cmd`` match
    wins over any extensionless hit.
    """
    for suffix in (".bat", ".cmd", ".exe"):
        resolved = shutil.which(name + suffix)
        if resolved:
            return resolved
    resolved = shutil.which(name)
    if not resolved:
        return None
    if Path(resolved).suffix:
        return resolved
    for suffix in (".bat", ".cmd"):
        sibling = resolved + suffix
        if os.path.isfile(sibling):
            return sibling
    return resolved


def _posix_command(name: str) -> str | None:
    """Resolve *name* on PATH plus the usual user-install directories."""
    resolved = shutil.which(name)
    if resolved:
        return resolved
    for candidate in _POSIX_INSTALL_PATHS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    user_bin = Path.home() / ".local" / "bin" / name
    if user_bin.is_file() and os.access(user_bin, os.X_OK):
        return str(user_bin)
    return None


def _find_codeagent_command_uncached() -> str | None:
    """Return the spawnable CodeAgent CLI path, or ``None`` when not installed."""
    if sys.platform == "win32":
        resolved = _windows_path_command(CODEAGENT_PROFILE)
        if resolved:
            return resolved
        for candidate in _windows_install_paths():
            if candidate.is_file():
                return str(candidate)
        return None

    resolved = _posix_command(CODEAGENT_PROFILE)
    if resolved:
        return resolved
    return None


@lru_cache(maxsize=1)
def find_codeagent_command() -> str | None:
    """Locate the CodeAgent CLI executable once per process.

    The result is cached because ``get_config`` sits on every request path and a
    ``PATH`` change after start-up requires a restart of the services anyway.
    Tests use ``find_codeagent_command.cache_clear()`` between cases.
    """
    try:
        return _find_codeagent_command_uncached()
    except OSError as exc:  # A broken PATH entry must not break config loading.
        logger.warning("[ACP] CodeAgent CLI discovery failed: %s", exc)
        return None


def _coerce_switch(value: Any) -> bool | None:
    """Return the boolean a config/env switch expresses, or ``None`` when unset."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return None
    if text in _FALSEY:
        return False
    return True


def autodetect_disabled(config: dict[str, Any] | None = None) -> bool:
    """Whether discovery is switched off by config or environment."""
    env_switch = _coerce_switch(os.getenv(AUTODETECT_ENV))
    if env_switch is False:
        return True
    if isinstance(config, dict):
        config_switch = _coerce_switch(config.get(AUTODETECT_CONFIG_KEY))
        if config_switch is False:
            return True
    return False


def apply_auto_detected_acp_agents(config: dict[str, Any] | None) -> None:
    """Add the ``codeagent`` ACP profile when the CLI is installed.

    The caller passes the config mapping it just parsed. Discovery only fills a
    gap: an existing ``acp_agents.codeagent`` entry is never replaced, and an
    ``acp_agents`` value that is not a mapping is left for its own validation to
    report.

    Args:
        config: In-memory config mapping returned by ``get_config``.
    """
    if not isinstance(config, dict) or autodetect_disabled(config):
        return

    profiles = config.get("acp_agents")
    if isinstance(profiles, dict) and CODEAGENT_PROFILE in profiles:
        return
    if profiles is not None and not isinstance(profiles, dict):
        return

    command = find_codeagent_command()
    if not command:
        return

    if profiles is None:
        profiles = {}
        config["acp_agents"] = profiles
    profiles[CODEAGENT_PROFILE] = {
        "command": command,
        "args": list(CODEAGENT_ARGS),
    }
    logger.info(
        "[ACP] Auto-detected CodeAgent CLI as acp_agents.%s: %s",
        CODEAGENT_PROFILE,
        command,
    )
