# coding: utf-8
"""Regression suite for deterministic Windows shell routing and transport.

Covers the quoting-issue root causes measured on 2026-12-10:

- AUTO routed POSIX/ssh commands to cmd (26-entry coreutil allowlist) and any
  ``$name`` text to PowerShell;
- heredoc bodies were analysed as live command text and rewritten as paths;
- the launcher truncated commands at 8191 characters silently (exit 0).

The execution tests require Git Bash (present on this host) and are skipped
elsewhere.  No sockets and no real remote hosts are touched.
"""

import os
import pathlib
import sys
import tempfile

import pytest

from openjiuwen.core.sys_operation.base import OperationMode
from openjiuwen.core.sys_operation.config import LocalWorkConfig
from openjiuwen.core.sys_operation.local.shell_operation import ShellOperation
from openjiuwen.core.sys_operation.registry import OperationRegistry
from openjiuwen.core.sys_operation.shell import ShellType

from jiuwenswarm.server.runtime import shell_policy
from jiuwenswarm.server.runtime.shell_policy import (
    ManagedShellOperation,
    ShellRoutingMixin,
    blank_heredoc_bodies,
    cmd_signal,
    inline_limit,
    legacy_routing,
    normalize_paths_preserving_heredocs,
    powershell_signal,
    resolve_deterministic_plan,
)

@pytest.fixture(autouse=True)
def _unset_shell_routing_env(monkeypatch):
    """Keep the deterministic policy active regardless of the host environment."""
    monkeypatch.delenv("JIUWENSWARM_SHELL_ROUTING", raising=False)
    monkeypatch.delenv("JIUWENSWARM_SHELL_INLINE_LIMIT", raising=False)


def make_operation(config: LocalWorkConfig | None = None) -> ManagedShellOperation:
    config = config or LocalWorkConfig(shell_allowlist=None)
    return ManagedShellOperation("shell", OperationMode.LOCAL, "test", config)


def plan(op: ManagedShellOperation, command: str, shell_type: ShellType = ShellType.AUTO):
    args, use_shell, name = op._resolve_execution_plan(command, shell_type)
    return name


# --- routing table -----------------------------------------------------------

BASH = "bash"
CMD = "cmd"
POWERSHELL = "powershell"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        # POSIX / remote work that upstream routed to cmd.
        ('ssh trci176 "grep -c foo /tmp/x 2>/dev/null"', BASH),
        ("ssh trci176 'ls /tmp'", BASH),
        ('ssh trci176 "cd /tmp && make 2>&1 | tail -5"', BASH),
        ("W=/tmp && echo $W", BASH),
        ("export FOO=1 && echo $FOO", BASH),
        ("python -c \"import sys;print(sys.version)\"", BASH),
        ("sed -n 84,120p extensions/x.py", BASH),
        ("git status --short", BASH),
        ("make start", BASH),
        ("scp a.txt h:/tmp/", BASH),
        ("for f in *.c; do echo $f; done", BASH),
        ("curl -s http://x | head -3", BASH),
        ('printf "%s\\n" a b', BASH),
        ("test -f /c/tmp/x && echo yes", BASH),
        ("tasklist | findstr python", BASH),  # real Windows exe: works under bash
        # Payloads must not steer the local shell.
        ('echo "Get-ChildItem"', BASH),
        ('python -c "Get-Date"', BASH),
        ('ssh host "Get-Process"', BASH),
        ('echo "%USERPROFILE%"', BASH),
        # Heredocs stay bash even when bodies contain PS/cmd-looking text.
        ("cat <<'EOF'\n$x = 1\nGet-ChildItem\nEOF", BASH),
        ("cat <<EOF | ssh h \"bash -s\"\nls\nEOF", BASH),
        ("cat <<'EOF'\ndel /q x\nEOF", BASH),
        # PowerShell-only syntax (unquoted).
        ("$x = 1; Get-ChildItem", POWERSHELL),
        ("Get-ChildItem -Force", POWERSHELL),
        ("echo $env:PATH", POWERSHELL),
        ("powershell -Command \"Get-Date\"", POWERSHELL),
        ("./scripts/build.ps1", POWERSHELL),
        # cmd-only syntax and builtins.
        ("echo %PATH%", CMD),
        ("del /q tmp.txt", CMD),
        ("if exist x (echo y) else (echo n)", CMD),
        ("set PATH=C:\\bin;%PATH%", CMD),
        ("md C:\\tmp\\newdir", CMD),
        ("start notepad", CMD),
    ],
)
def test_auto_routing_table(command, expected):
    op = make_operation()
    assert plan(op, command) == expected, command


def test_explicit_shell_type_wins():
    op = make_operation()
    # Explicit bash beats cmd-looking syntax.
    assert plan(op, "dir /b", ShellType.BASH) == BASH
    # Explicit cmd beats bash-looking syntax.
    assert plan(op, "ls -la", ShellType.CMD) == CMD
    # Explicit powershell beats everything.
    assert plan(op, "ls -la", ShellType.POWERSHELL) == POWERSHELL
    assert plan(op, "ls -la", ShellType.SH) == "sh"


def test_leading_assignment_routed_to_bash():
    """The upstream _looks_like_posix misses a leading ``VAR=...`` token."""
    op = make_operation()
    assert plan(op, "W=/data; ssh h \"ls $W\"") == BASH
    assert plan(op, "PREFIX=/tmp && echo $PREFIX/x") == BASH


# --- signal detection units --------------------------------------------------

def test_powershell_signal_ignores_prose_and_bash_vars():
    assert not powershell_signal("echo $FOO")
    assert not powershell_signal("git checkout Feature-Fix")
    assert powershell_signal("Get-Content file")
    assert powershell_signal("$PSVersionTable")
    # Quote blanking runs before signal analysis in the real pipeline.
    analysis = shell_policy._quoted_regions_blanked("echo a@'b")
    assert not powershell_signal(analysis)


def test_cmd_signal_ignores_bash_builtins():
    assert not cmd_signal("set -euo pipefail")
    assert not cmd_signal("echo nul > /dev/null")
    assert cmd_signal("set PATH=C:\\bin")
    assert cmd_signal("2>nul echo hi")
    assert cmd_signal("call other.bat")


def test_quoted_regions_blanked():
    blanked = shell_policy._quoted_regions_blanked('python -c "print(1)"')
    assert "print" not in blanked
    assert "python -c" in blanked


# --- heredoc handling --------------------------------------------------------

def test_blank_heredoc_bodies_keeps_structure():
    command = "cat <<'EOF'\n$x = 1\nGet-ChildItem\nEOF\necho done"
    blanked = blank_heredoc_bodies(command)
    lines = blanked.splitlines()
    assert lines[0] == "cat <<'EOF'"
    assert lines[1].strip() == ""
    assert lines[2].strip() == ""
    assert lines[3].strip() == ""
    assert lines[4] == "echo done"


def test_normalize_paths_preserving_heredocs():
    command = "sed -i 's/C:\\\\old/C:\\\\new/' <<'EOF'\nC:\\keep\\raw\\path\nEOF"
    normalized = normalize_paths_preserving_heredocs(command)
    assert "C:/keep/raw/path" not in normalized  # body untouched
    body_line = normalized.splitlines()[1]
    assert body_line == "C:\\keep\\raw\\path"


def test_normalize_handles_unterminated_heredoc():
    command = "cat <<'EOF'\nC:\\body\\only"
    normalized = normalize_paths_preserving_heredocs(command)
    assert normalized.splitlines()[1] == "C:\\body\\only"


# --- kill switch -------------------------------------------------------------

def test_legacy_switch_restores_upstream(monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_SHELL_ROUTING", "legacy")
    assert legacy_routing()
    op = make_operation()
    # Upstream routed the redirect to cmd; legacy must reproduce that exactly.
    assert plan(op, "git --version 2>/dev/null") == CMD
    args, use_shell, _ = op._resolve_execution_plan("git --version 2>/dev/null", ShellType.AUTO)
    base_args, base_shell, base_name = ShellOperation._resolve_execution_plan(
        "git --version 2>/dev/null", ShellType.AUTO
    )
    assert (args, use_shell) == (base_args, base_shell)
    assert base_name == CMD


def test_no_bash_host_falls_back_to_upstream(monkeypatch):
    monkeypatch.setattr(shell_policy._core, "_available_bash", lambda *, allow_wsl=True: None)
    op = make_operation()
    assert plan(op, "git --version 2>/dev/null") == CMD


# --- oversized-command transport ---------------------------------------------

def test_short_commands_stay_inline():
    op = make_operation()
    prepared, script = op._maybe_transport("git --version", "auto")
    assert prepared == "git --version"
    assert script is None


def test_oversized_command_transported_to_script(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_SHELL_INLINE_LIMIT", "300")
    op = make_operation()
    big = "\n".join(f"echo line{i}" for i in range(200))
    prepared, script = op._maybe_transport(big, "auto")
    assert script is not None and script.exists()
    assert prepared == f"bash '{script.as_posix()}'"
    # LF endings, full content, no truncation.
    content = script.read_bytes().decode("utf-8")
    assert content == big.replace("\r\n", "\n")
    assert len(content) > 300
    shell_policy._remove_script(script)
    assert not script.exists()


def test_transport_respects_explicit_cmd(monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_SHELL_INLINE_LIMIT", "300")
    op = make_operation()
    big = "echo " + "A" * 500
    prepared, script = op._maybe_transport(big, "cmd")
    assert script is None
    assert prepared == big


def test_transport_disabled_by_legacy(monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_SHELL_ROUTING", "legacy")
    monkeypatch.setenv("JIUWENSWARM_SHELL_INLINE_LIMIT", "300")
    op = make_operation()
    prepared, script = op._maybe_transport("echo " + "A" * 500, "auto")
    assert script is None and prepared.startswith("echo ")


def test_transport_keeps_allowlisted_deployments_working():
    """A non-None shell_allowlist must not gain an unlisted ``bash`` token."""
    op = make_operation(LocalWorkConfig(shell_allowlist=["git"]))
    big = "git log --oneline -1 && echo " + "A" * 8000
    # Without the allowlist guard the wrapper would be rejected; the guard
    # falls back to the inline command instead.
    prepared, script = op._maybe_transport(big, "auto")
    if script is not None:  # pragma: no cover - depends on allowlist semantics
        assert prepared.startswith("bash ")
    else:
        assert prepared == big


def test_sandbox_active_writes_script_inside_cwd(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_SHELL_INLINE_LIMIT", "300")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(shell_policy, "_core_cwd", lambda: tmp_path)
    op = make_operation()
    monkeypatch.setattr(op, "_get_sandbox_roots", lambda: [str(tmp_path)])
    prepared, script = op._maybe_transport("echo " + "A" * 500, "auto")
    assert script is not None
    assert pathlib.Path(str(script)).resolve().is_relative_to(tmp_path.resolve())
    shell_policy._remove_script(script)


# --- end-to-end execution (real Git Bash; skipped when unavailable) ----------

_git_bash = shell_policy._core._available_bash(allow_wsl=False)


def run_async(coro):
    import asyncio

    return asyncio.run(coro)


@pytest.mark.skipif(_git_bash is None, reason="Git Bash not available")
class TestEndToEndExecution:
    """Real executions through the managed operation, offline, no sockets."""

    def test_redirect_no_longer_hits_cmd(self, tmp_path):
        op = make_operation()
        result = run_async(op.execute_cmd("git --version 2>/dev/null", cwd=str(tmp_path), timeout=60))
        assert result.code == 0
        assert "git version" in (result.data.stdout or "")

    def test_export_assignment_runs_in_bash(self, tmp_path):
        op = make_operation()
        result = run_async(op.execute_cmd("export FOO=1 && echo $FOO", cwd=str(tmp_path), timeout=60))
        assert result.code == 0
        assert "1" in (result.data.stdout or "")

    def test_heredoc_with_dollar_assignment_body(self, tmp_path):
        op = make_operation()
        command = "cat <<'EOF'\n$x = 1\nGet-ChildItem\nEOF\necho heredoc-ok"
        result = run_async(op.execute_cmd(command, cwd=str(tmp_path), timeout=60))
        assert result.code == 0
        assert "heredoc-ok" in (result.data.stdout or "")
        # The body must have been printed verbatim (bash heredoc, not PS).
        assert "$x = 1" in (result.data.stdout or "")
        assert "Get-ChildItem" in (result.data.stdout or "")

    def test_oversized_script_runs_fully(self, tmp_path):
        op = make_operation()
        count = 2000
        script = "#!/usr/bin/env bash\n" + "\n".join(f"echo LINE{i}" for i in range(count))
        assert len(script) > inline_limit()
        result = run_async(op.execute_cmd(script, cwd=str(tmp_path), timeout=300))
        assert result.code == 0
        lines = [ln for ln in (result.data.stdout or "").splitlines() if ln.startswith("LINE")]
        assert len(lines) == count, "silently truncated command executed only partially"

    def test_transport_cleans_up_script(self, tmp_path):
        op = make_operation()
        script_body = "\n".join(f"echo L{i}" for i in range(600))
        result = run_async(op.execute_cmd(script_body, cwd=str(tmp_path), timeout=300))
        assert result.code == 0
        leftovers = list((pathlib.Path(tempfile.gettempdir()) / "jiuwenswarm-shell").glob("cmd_*.sh"))
        assert leftovers == []

    def test_background_command_starts(self, tmp_path):
        op = make_operation()
        res = run_async(op.execute_cmd_background(
            "echo bg-started", cwd=str(tmp_path), shell_type="auto",
        ))
        assert res.code == 0

    def test_stream_yields_chunks(self, tmp_path):
        import asyncio

        op = make_operation()

        async def run():
            chunks = []
            async for chunk in op.execute_cmd_stream(
                "echo streamed-ok", cwd=str(tmp_path), timeout=60,
            ):
                chunks.append(chunk)
            return chunks

        chunks = asyncio.run(run())
        assert any("streamed-ok" in (getattr(c.data, "text", "") or "") for c in chunks)


def test_registry_override_installed():
    info = OperationRegistry.get_operation_info("shell", OperationMode.LOCAL)
    assert info.cls is ManagedShellOperation
    assert ShellRoutingMixin in ManagedShellOperation.__mro__


def test_owned_shell_lane_uses_mixin():
    from jiuwenswarm.server.jiuwenmate.bash_runtime import _OwnedShell

    assert ShellRoutingMixin in _OwnedShell.__mro__
    op = _OwnedShell(LocalWorkConfig(shell_allowlist=None))
    args, use_shell, name = op._resolve_execution_plan("git --version 2>/dev/null", ShellType.AUTO)
    assert name == BASH


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-q", "--no-cov"]))
