# coding: utf-8
"""Two-lane command routing."""

from __future__ import annotations

import os

from remote_ops.core.routing import (
    ENV_LOCAL_PATHS,
    LANE_LOCAL,
    LANE_REMOTE,
    is_local_script,
    local_roots,
    route_command,
    script_token,
    strip_local_prefix,
)


def test_plain_command_is_remote():
    route = route_command("ls -la /srv/app")
    assert route.lane == LANE_REMOTE
    assert route.is_local is False


def test_relative_script_stays_remote():
    assert route_command("python scripts/build.py").lane == LANE_REMOTE


def test_absolute_script_inside_the_workspace_is_local(tmp_path):
    script = tmp_path / "skills" / "report" / "scripts" / "run.py"
    script.parent.mkdir(parents=True)
    script.write_text("print('x')", encoding="utf-8")

    route = route_command(f"python {script}", workspace=tmp_path)

    assert route.lane == LANE_LOCAL
    assert "agent-local script" in route.reason


def test_script_outside_the_workspace_is_remote(tmp_path):
    outside = tmp_path.parent / "elsewhere" / "run.py"
    assert route_command(f"python {outside}", workspace=tmp_path).lane == LANE_REMOTE


def test_bare_interpreter_is_remote(tmp_path):
    assert route_command("python -V", workspace=tmp_path).lane == LANE_REMOTE
    assert route_command("bash -c 'echo hi'", workspace=tmp_path).lane == LANE_REMOTE


def test_explicit_prefix_forces_local_and_is_stripped():
    route = route_command("  @local python3 skills/report/run.py")
    assert route.lane == LANE_LOCAL
    assert route.command == "python3 skills/report/run.py"
    assert "explicit" in route.reason


def test_explicit_prefix_keeps_a_plain_command_intact():
    route = route_command("@local\techo hello")
    assert route.lane == LANE_LOCAL
    assert route.command == "echo hello"


def test_prefix_requires_a_separator():
    assert route_command("@locally echo hello").lane == LANE_REMOTE


def test_strip_local_prefix_returns_none_without_a_prefix():
    assert strip_local_prefix("echo hi") is None
    assert strip_local_prefix("@local") == ""
    assert strip_local_prefix("@local echo") == "echo"


def test_leading_assignment_does_not_hide_the_script(tmp_path):
    script = tmp_path / "plugins" / "tool.py"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")

    assert route_command(f"DEBUG=1 python {script}", workspace=tmp_path).lane == LANE_LOCAL


def test_extra_roots_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_LOCAL_PATHS, str(tmp_path))
    script = tmp_path / "anything.py"
    script.write_text("", encoding="utf-8")

    assert route_command(f"python {script}", workspace=None).lane == LANE_LOCAL


def test_local_roots_include_the_workspace_subdirectories(tmp_path):
    roots = local_roots(workspace=tmp_path)
    for name in ("skills", "plugins", "mcp", "memory", "todo"):
        assert os.path.join(str(tmp_path), name) in roots


def test_local_roots_are_absolute_and_unique(tmp_path):
    roots = local_roots(workspace=tmp_path, extra=[str(tmp_path / "strategies"), str(tmp_path / "strategies")])
    assert all(os.path.isabs(root) for root in roots)
    assert roots.count(os.path.join(str(tmp_path), "strategies")) == 1


def test_is_local_script_rejects_relative_paths(tmp_path):
    assert is_local_script("skills/x/run.py", local_roots(workspace=tmp_path)) is False
    assert is_local_script(None, local_roots(workspace=tmp_path)) is False


def test_script_token_skips_interpreter_options():
    assert script_token(["python", "-u", "/abs/run.py", "arg"]) == "/abs/run.py"
    assert script_token(["bash", "/abs/run.sh"]) == "/abs/run.sh"
    assert script_token(["/abs/run.sh", "arg"]) == "/abs/run.sh"


def test_script_token_without_a_script_is_none():
    assert script_token([]) is None
    assert script_token(["python"]) is None
    assert script_token(["VAR=1"]) is None


def test_shell_metacharacters_do_not_unbalance_the_parse():
    assert route_command("echo 'unbalanced").lane == LANE_REMOTE


def test_empty_command_is_remote():
    assert route_command("").lane == LANE_REMOTE
