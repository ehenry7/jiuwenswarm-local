# coding: utf-8
"""Deterministic Windows shell routing and oversized-command transport.

The upstream ``ShellOperation`` resolves ``shell_type="auto"`` on Windows with a
26-entry coreutil allowlist and a bare ``$name`` pattern, so most agent commands
(``ssh``, ``python``, ``git``, ``make``, ``printf``, ``export``, heredocs) fall
through to ``cmd``, and ``echo $FOO`` pulls a bash command into PowerShell.
Measured on this host (2026-12-10):

- ``git --version 2>/dev/null`` -> cmd -> ``The system cannot find the path
  specified.`` (cmd resolves ``/dev/null`` as ``C:\\dev\\null``).
- ``export FOO=1 && echo $FOO`` -> powershell -> exit -1, no output.
- ``cat <<'EOF'`` bodies containing ``$x = 1`` -> powershell -> ``Missing file
  specification after redirection operator``.
- The launcher receives the whole command as one argv and truncates it at
  8191 characters *silently*: a 20 000-char script executes only its first
  ~8 186 characters and reports exit 0 ("success").

This module installs a bash-first policy while keeping explicit ``shell_type``
authoritative.  It is wired at both local ``ShellOperation`` construction sites:

- the operation registry (``@operation`` override) so every
  ``SysOperation(...).shell()`` lane uses it, and
- ``jiuwenswarm.server.jiuwenmate.bash_runtime._OwnedShell`` via the mixin.

Kill switch: ``JIUWENSWARM_SHELL_ROUTING=legacy`` restores the upstream
behaviour entirely (routing and transport).
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import tempfile
import time
from typing import Optional

from openjiuwen.core.common.exception.codes import StatusCode
from openjiuwen.core.common.exception.errors import build_error
from openjiuwen.core.common.logging import LogEventType, sys_operation_logger
from openjiuwen.core.sys_operation.base import OperationMode
from openjiuwen.core.sys_operation.local import shell_operation as _core
from openjiuwen.core.sys_operation.local.shell_operation import ShellOperation
from openjiuwen.core.sys_operation.registry import OperationRegistry, operation
from openjiuwen.core.sys_operation.result import ExecuteCmdResult
from openjiuwen.core.sys_operation.shell import ShellType

_ROUTING_MODE_ENV = "JIUWENSWARM_SHELL_ROUTING"
_ROUTING_MODE_DETERMINISTIC = "deterministic"
_ROUTING_MODE_LEGACY = "legacy"
_INLINE_LIMIT_ENV = "JIUWENSWARM_SHELL_INLINE_LIMIT"
_INLINE_LIMIT_DEFAULT = 7000  # measured Git Bash/cmd launcher truncation: 8191
_TRANSPORT_DIR_NAME = "jiuwenswarm-shell"
_TRANSPORT_STALE_SECONDS = 6 * 3600


def routing_mode() -> str:
    """Return the active routing mode (``deterministic`` by default)."""
    raw = (os.getenv(_ROUTING_MODE_ENV) or "").strip().lower()
    if raw == _ROUTING_MODE_LEGACY:
        return _ROUTING_MODE_LEGACY
    return _ROUTING_MODE_DETERMINISTIC


def legacy_routing() -> bool:
    """True when the deterministic policy is disabled by env."""
    return routing_mode() == _ROUTING_MODE_LEGACY


def inline_limit() -> int:
    """Maximum command length executed inline before script transport."""
    try:
        value = int(os.getenv(_INLINE_LIMIT_ENV) or _INLINE_LIMIT_DEFAULT)
    except ValueError:
        return _INLINE_LIMIT_DEFAULT
    return max(256, value)


# --- heredoc handling -------------------------------------------------------

_HEREDOC_OPENER_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _line_end(line: str) -> tuple[str, str]:
    """Split a line into (text_without_newline, newline)."""
    stripped = line.rstrip("\r\n")
    return stripped, line[len(stripped):]


def _iter_heredoc_lines(lines: list[str]):
    """Yield (index, inside_heredoc_body) for each line, tracking open heredocs."""
    inside_tag: Optional[str] = None
    for index, line in enumerate(lines):
        text, _ = _line_end(line)
        if inside_tag is not None:
            yield index, True
            if text.strip() == inside_tag:
                inside_tag = None
            continue
        match = _HEREDOC_OPENER_RE.search(line)
        if match:
            inside_tag = match.group(2)
        yield index, False


def blank_heredoc_bodies(command: str) -> str:
    """Return command text with heredoc bodies blanked (line structure kept).

    Used for signal analysis only: a ``$x = 1`` or ``Get-ChildItem`` inside a
    heredoc body must not reroute the surrounding command to PowerShell.
    """
    lines = command.splitlines(keepends=True)
    body_flags = dict(_iter_heredoc_lines(lines))
    out = []
    for index, line in enumerate(lines):
        if body_flags.get(index):
            text, ending = _line_end(line)
            out.append(" " * len(text) + ending)
        else:
            out.append(line)
    return "".join(out)


def normalize_paths_preserving_heredocs(command: str) -> str:
    """Apply the upstream Windows path rewrite outside heredoc bodies.

    The upstream ``_normalize_windows_paths_for_bash`` rewrites ``C:\\a`` to
    ``C:/a`` across the whole command text, including inside quoted heredoc
    bodies that are data (regex snippets, remote script content), which is the
    "heredoc mangled the regex backslashes" failure class.
    """
    if os.name != "nt" or not command:
        return command
    lines = command.splitlines(keepends=True)
    body_flags = dict(_iter_heredoc_lines(lines))
    out = []
    for index, line in enumerate(lines):
        if body_flags.get(index):
            out.append(line)
        else:
            out.append(_core._normalize_windows_paths_for_bash(line))
    return "".join(out)


# --- shell signal detection -------------------------------------------------

# PowerShell approved-verb cmdlets (curated common set). ``Foo-Bar`` shaped
# prose is excluded by requiring a known verb.
_POWERSHELL_VERBS = (
    "Add", "Backup", "Block", "Checkpoint", "Clear", "Close", "Compare", "Complete", "Compress",
    "Confirm", "Connect", "Convert", "ConvertFrom", "ConvertTo", "Copy", "Debug", "Disable",
    "Disconnect", "Dismount", "Edit", "Enable", "Enter", "Exit", "Expand", "Export", "Find",
    "Foreach", "ForEach", "Format", "Get", "Grant", "Group", "Hide", "Import", "Initialize",
    "Install", "Invoke", "Join", "Limit", "Lock", "Measure", "Merge", "Mount", "Move", "New",
    "Open", "Optimize", "Out", "Ping", "Pop", "Protect", "Publish", "Push", "Read", "Receive",
    "Redo", "Register", "Remove", "Rename", "Repair", "Request", "Reset", "Resize", "Resolve",
    "Restart", "Restore", "Resume", "Revoke", "Save", "Search", "Select", "Send", "Set", "Show",
    "Skip", "Split", "Start", "Step", "Stop", "Submit", "Suspend", "Switch", "Sync", "Test",
    "Trace", "Unblock", "Undo", "Uninstall", "Unlock", "Unprotect", "Unpublish", "Unregister",
    "Update", "Use", "Wait", "Watch", "Write",
)
_CMDLET_RE = re.compile(
    r"(?<![A-Za-z0-9_/\-])(" + "|".join(sorted(_POWERSHELL_VERBS)) + r")-[A-Za-z][A-Za-z0-9]*\b"
)
_PS_STRONG_RE = re.compile(
    r"\$env:[A-Za-z_]\w*"
    r"|\$PSVersionTable"
    r"|\$LASTEXITCODE"
    r"|\$MyInvocation"
    r"|\$PSScriptRoot"
    r"|\$Profile\b"
    r"|@'[\s\S]|@\"[\s\S]"
    r"|\S+\.ps1\b"
)
_PS_ASSIGNMENT_RE = re.compile(r"(^|[\s;(])\$[A-Za-z_][A-Za-z0-9_]*\s*[-+*/]?=(?!=)")

# cmd-only syntax and builtins (no Git Bash equivalent or different semantics).
# Windows exes reachable from PATH (tasklist, robocopy, reg, ...) are NOT listed:
# Git Bash executes them unchanged, so they must stay on the bash-first route.
_CMD_BUILTIN_TOKENS = frozenset({
    "assoc", "call", "cls", "color", "del", "endlocal", "ftype", "goto", "md",
    "mklink", "pause", "rd", "ren", "setlocal", "start", "title", "ver",
})
_CMD_SYNTAX_RE = re.compile(
    r"\bif\s+exist\b"
    r"|\bfor\s+/[drlf]\b"
    r"|%[A-Za-z_][A-Za-z0-9_]*%"
    r"|>\s*nul\b"
    r"|(^|[\s;])set\s+[A-Za-z_][A-Za-z0-9_]*\s*="
    r"|^\s*::",
    re.M,
)


def _quoted_regions_blanked(text: str) -> str:
    """Blank double/single-quoted regions so remote/payload text is not analysed.

    ``python -c "print('x')"` and ``ssh host "Get-Process"`` must not be routed
    by the payload text; the local shell only has to deliver it intact.
    """
    out = []
    quote: Optional[str] = None
    for char in text:
        if quote is not None:
            if char == quote:
                quote = None
            out.append(" ")
        elif char in {'"', "'"}:
            quote = char
            out.append(" ")
        else:
            out.append(char)
    return "".join(out)


def powershell_signal(analysis_text: str) -> bool:
    """PowerShell-only syntax found outside quotes/heredocs."""
    if _CMDLET_RE.search(analysis_text):
        return True
    if _PS_STRONG_RE.search(analysis_text):
        return True
    if _PS_ASSIGNMENT_RE.search(analysis_text):
        return True
    return False


def cmd_signal(analysis_text: str) -> bool:
    """cmd-only syntax or cmd builtins found outside quotes/heredocs."""
    if _CMD_SYNTAX_RE.search(analysis_text):
        return True
    try:
        tokens = shlex.split(analysis_text.strip(), posix=False)
    except ValueError:
        tokens = analysis_text.split()
    if not tokens:
        return False
    base = _core._strip_matching_quotes(tokens[0]).rsplit("/", maxsplit=1)[-1]
    base = base.rsplit("\\", maxsplit=1)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base in _CMD_BUILTIN_TOKENS


# --- routing ----------------------------------------------------------------

def resolve_deterministic_plan(command: str, shell_type: ShellType) -> tuple[list[str] | str, bool, str]:
    """Resolve the execution plan under the deterministic (bash-first) policy.

    Returns the same ``(args_or_cmd, use_shell, resolved_shell_name)`` tuple as
    the upstream ``ShellOperation._resolve_execution_plan``.
    """
    command = command or ""

    if shell_type == ShellType.POWERSHELL:
        exe = _core._available_powershell()
        resolved = _core._unwrap_powershell_command(command) or command
        return [exe, "-NoProfile", "-NonInteractive", "-Command", resolved], False, "powershell"
    if shell_type == ShellType.CMD:
        return command, True, "cmd"
    if shell_type in {ShellType.BASH, ShellType.SH}:
        exe = _core._available_bash() if shell_type == ShellType.BASH else _core._available_sh()
        if not exe:
            raise build_error(
                StatusCode.SYS_OPERATION_SHELL_EXECUTION_ERROR,
                execution="_resolve_execution_plan",
                error_msg=f"shell '{shell_type.value}' is not available on this system",
            )
        normalized = normalize_paths_preserving_heredocs(command)
        return ([exe, "-lc", normalized] if shell_type == ShellType.BASH
                else [exe, "-c", normalized]), False, shell_type.value

    # AUTO below.
    wrapper = _core._unwrap_powershell_command(command)
    if wrapper is not None:
        exe = _core._available_powershell()
        return [exe, "-NoProfile", "-NonInteractive", "-Command", wrapper], False, "powershell"

    bash_exe = _core._available_bash(allow_wsl=False)
    if not bash_exe:
        # Hosts without Git Bash keep the upstream heuristics verbatim.
        return ShellOperation._resolve_execution_plan(command, ShellType.AUTO)

    analysis = blank_heredoc_bodies(command)
    analysis = _quoted_regions_blanked(analysis)
    if cmd_signal(analysis):
        return command, True, "cmd"
    if powershell_signal(analysis):
        exe = _core._available_powershell()
        return [exe, "-NoProfile", "-NonInteractive", "-Command", command], False, "powershell"
    return [bash_exe, "-lc", normalize_paths_preserving_heredocs(command)], False, "bash"


class ShellRoutingMixin:
    """Mixin for local ``ShellOperation`` subclasses.

    Overrides ``_resolve_execution_plan`` (deterministic Windows routing) and
    the three ``execute_cmd*`` entry points (oversized-command script
    transport).  Explicit ``shell_type`` always wins over the heuristic.
    """

    # -- routing ------------------------------------------------------------

    def _resolve_execution_plan(self, command: str, shell_type: ShellType):
        if os.name != "nt" or legacy_routing():
            return ShellOperation._resolve_execution_plan(command, shell_type)
        return resolve_deterministic_plan(command, shell_type)

    # -- oversized-command transport ----------------------------------------

    def _maybe_transport(self, command: str, shell_type) -> tuple[str, Optional[pathlib.Path]]:
        """Return ``(command_to_run, transport_script_path_or_None)``.

        Commands longer than ``inline_limit()`` are written to a temp script
        and executed as ``bash <script>``: the launcher argv stays tiny, so
        the 8191-character silent truncation can no longer cut scripts.
        """
        if os.name != "nt" or legacy_routing():
            return command, None
        limit = inline_limit()
        if len(command) <= limit:
            return command, None
        try:
            shell_enum = ShellType.from_str(shell_type)
        except Exception:  # noqa: BLE001 - unknown shell_type: no transport
            return command, None
        try:
            args, use_shell, resolved_name = self._resolve_execution_plan(command, shell_enum)
        except Exception:  # noqa: BLE001 - routing errors surface via execution
            return command, None
        if use_shell or not isinstance(args, list) or resolved_name not in {"bash", "sh"}:
            # Only bash/sh lanes are transported; cmd/powershell failures are
            # loud (``The command line is too long.``) rather than silent.
            return command, None
        script_path = self._write_transport_script(command)
        transported = f"bash {shlex.quote(script_path.as_posix())}"
        if not self._check_allowlist(transported):
            # Deployments with a shell allowlist would reject the ``bash``
            # wrapper; keep the inline command instead of breaking them.
            _remove_script(script_path)
            return command, None
        sys_operation_logger.info(
            "shell_policy: inline limit %d exceeded (%d chars); transported to %s",
            limit, len(command), script_path,
            event_type=LogEventType.SYS_OP_START,
            metadata={"command_head": command[:200]},
        )
        return transported, script_path

    def _write_transport_script(self, command: str) -> pathlib.Path:
        """Persist an oversized command as a POSIX script and return its path.

        The script is written as UTF-8 bytes with LF endings so CRLF payloads
        do not break bash, and placed inside the sandbox root when a sandbox
        is active (the command text references the path).
        """
        text = command.replace("\r\n", "\n")
        directory = pathlib.Path(tempfile.gettempdir()) / _TRANSPORT_DIR_NAME
        filename = f"cmd_{time.time_ns()}.sh"
        if self._get_sandbox_roots():
            cwd = _core_cwd() or pathlib.Path.cwd()
            directory = cwd
            filename = f".jiuwenswarm-shell-{time.time_ns()}.sh"
        directory.mkdir(parents=True, exist_ok=True)
        _sweep_stale_scripts(directory)
        path = directory / filename
        path.write_bytes(text.encode("utf-8"))
        return path

    # -- execute wrappers ----------------------------------------------------

    async def execute_cmd(self, command: str, **kwargs) -> ExecuteCmdResult:
        prepared, script_path = self._maybe_transport(command, kwargs.get("shell_type", "auto"))
        try:
            return await super().execute_cmd(prepared, **kwargs)  # type: ignore[safe-super]
        finally:
            _remove_script(script_path)

    async def execute_cmd_background(self, command: str, **kwargs):
        prepared, _ = self._maybe_transport(command, kwargs.get("shell_type", "auto"))
        # Background processes may outlive this call; the temp script is
        # reclaimed by the stale sweep instead of being deleted under it.
        return await super().execute_cmd_background(prepared, **kwargs)  # type: ignore[safe-super]

    async def execute_cmd_stream(self, command: str, **kwargs):
        prepared, script_path = self._maybe_transport(command, kwargs.get("shell_type", "auto"))
        try:
            async for chunk in super().execute_cmd_stream(prepared, **kwargs):  # type: ignore[safe-super]
                yield chunk
        finally:
            _remove_script(script_path)


# --- transport helpers -------------------------------------------------------

def _core_cwd() -> Optional[pathlib.Path]:
    try:
        from openjiuwen.core.sys_operation.cwd import get_cwd
        value = get_cwd()
        return pathlib.Path(value) if value else None
    except Exception:  # noqa: BLE001
        return None


def _sweep_stale_scripts(directory: pathlib.Path) -> None:
    """Delete transported scripts older than the stale horizon (background runs)."""
    now = time.time()
    try:
        for entry in directory.glob("cmd_*.sh"):
            try:
                if now - entry.stat().st_mtime > _TRANSPORT_STALE_SECONDS:
                    entry.unlink(missing_ok=True)
            except OSError:
                continue
    except OSError:
        pass


def _remove_script(path: Optional[pathlib.Path]) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


# --- registry override -------------------------------------------------------

@operation(name="shell", mode=OperationMode.LOCAL,
           description="local shell operation (jiuwenswarm deterministic routing)")
class ManagedShellOperation(ShellRoutingMixin, ShellOperation):
    """Local shell operation with deterministic Windows routing and transport."""


def ensure_registered() -> None:
    """Idempotently register the override (import side effect already does it)."""
    OperationRegistry.register(ManagedShellOperation)


ensure_registered()
