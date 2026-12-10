# coding: utf-8
"""Command safety re-check.

Substituting a tool result means the harness never runs the ``bash`` tool, and
therefore never runs the safety wrapper installed around it
(``jiuwenswarm.agents.harness.common.tools.bash_tool_safety``). The check has to
be applied here instead.

The harness implementation is used when it is importable so the plugin inherits
its rules verbatim. A small conservative fallback keeps the plugin safe when it
is exercised outside a JiuwenSwarm runtime.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_FALLBACK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+(-[a-zA-Z]*\s+)*-?[a-zA-Z]*[rf][a-zA-Z]*\s+/(\s|$)"), "refusing to remove the filesystem root"),
    (re.compile(r"\bmkfs(\.[a-z0-9]+)?\b"), "refusing to format a filesystem"),
    (re.compile(r"\bdd\b[^\n]*\bof=/dev/(sd|nvme|hd|vd)"), "refusing to overwrite a block device"),
    (re.compile(r"\b(shutdown|reboot|halt|poweroff)\b"), "refusing to power-cycle the host"),
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "refusing to run a fork bomb"),
)

_import_attempted = False
_harness_check = None


def _load_harness_check():
    """Import the harness safety check once. Returns ``None`` when unavailable."""
    global _import_attempted, _harness_check
    if _import_attempted:
        return _harness_check
    _import_attempted = True
    try:
        from jiuwenswarm.agents.harness.common.tools.command_tools import _check_command_safety
    except Exception as exc:  # noqa: BLE001 - optional host dependency
        logger.debug("remote_ops: harness command safety unavailable (%s); using fallback", exc)
        return None
    _harness_check = _check_command_safety
    return _harness_check


def check_command_safety(command: str) -> str | None:
    """Return a refusal message when ``command`` must not run, else ``None``.

    The harness check runs first because it carries the project-specific rules
    (for example protection of the agent's own backend processes). Its rules are
    written for the *local* machine, so the fallback patterns are applied on top
    rather than instead: a command that is merely unwise locally can be
    destructive on a shared target.
    """
    harness = _load_harness_check()
    if harness is not None:
        try:
            reason = harness(command)
        except Exception as exc:  # noqa: BLE001 - a broken host check must not block work
            logger.warning("remote_ops: harness safety check raised (%s); using fallback", exc)
        else:
            if reason:
                return reason
    for pattern, message in _FALLBACK_PATTERNS:
        if pattern.search(command):
            return f"[REMOTE_OPS_BLOCKED] {message}: {command.strip()[:200]}"
    return None
