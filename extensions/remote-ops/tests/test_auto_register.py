# coding: utf-8
"""Automatic registration of hosts seen in commands, and the local lane."""

from __future__ import annotations

import pytest
from support import SESSION_ID, bind_session, build_ctx, run_hook

from remote_ops.core.routing import ENV_LOCAL_PATHS


def bash(rail, command):
    ctx = build_ctx(tool_name="bash", args={"command": command})
    run_hook(rail, ctx)
    return ctx


def test_an_ssh_command_registers_the_target(state_dir):
    rail, factory, service = bind_session(state_dir)

    ctx = bash(rail, "ssh deploy@10.9.9.9 uptime")

    observed = service.inventory.get("deploy@10.9.9.9:22")
    assert observed is not None
    assert observed.status == "observed"
    assert observed.via == "command"
    assert ctx.inputs.tool_result.data["observed_hosts"] == ["deploy@10.9.9.9:22"]
    assert "registered remote target" in ctx.inputs.tool_result.data["content"]


def test_observation_never_steals_the_binding(state_dir):
    rail, factory, service = bind_session(state_dir)
    bound = service.binding(SESSION_ID).key

    bash(rail, "ssh -p 2222 ops@10.9.9.9")

    assert service.binding(SESSION_ID).key == bound
    assert service.inventory.get("ops@10.9.9.9:2222").status == "observed"


def test_a_command_without_a_host_records_nothing(state_dir):
    rail, factory, service = bind_session(state_dir)

    ctx = bash(rail, "ls -la")

    assert len(service.inventory.targets()) == 1
    assert "observed_hosts" not in ctx.inputs.tool_result.data


def test_local_lane_leaves_the_command_to_the_local_shell(state_dir):
    rail, factory, _ = bind_session(state_dir)
    before = len(factory.last.calls)

    ctx = bash(rail, "@local echo hello")

    assert len(factory.last.calls) == before, "nothing may run on the target"
    assert ctx.inputs.tool_args["command"] == "echo hello"
    assert "_skip_tool" not in ctx.extra


def test_local_lane_still_records_a_named_host(state_dir, monkeypatch):
    rail, factory, service = bind_session(state_dir)

    bash(rail, "@local ssh ops@10.7.7.7")

    assert service.inventory.get("ops@10.7.7.7:22") is not None


def test_a_workspace_script_runs_locally(state_dir, tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_LOCAL_PATHS, str(tmp_path))
    script = tmp_path / "report.py"
    script.write_text("print('x')", encoding="utf-8")
    rail, factory, _ = bind_session(state_dir)
    before = len(factory.last.calls)

    ctx = bash(rail, f"python {script}")

    assert len(factory.last.calls) == before
    assert "_skip_tool" not in ctx.extra
    assert ctx.inputs.tool_args["command"] == f"python {script}"


def test_a_relative_script_still_runs_remotely(state_dir, monkeypatch):
    monkeypatch.setenv(ENV_LOCAL_PATHS, "/srv/app")
    rail, factory, _ = bind_session(state_dir)

    ctx = bash(rail, "python scripts/build.py")

    assert ctx.inputs.tool_result.success is True
    assert "ran: python scripts/build.py" in ctx.inputs.tool_result.data["stdout"]


def test_local_lane_does_not_bypass_the_empty_command_check(state_dir):
    rail, factory, _ = bind_session(state_dir)

    ctx = bash(rail, "@local")

    assert ctx.inputs.tool_args["command"] == ""
    assert "_skip_tool" not in ctx.extra


def test_the_safety_check_applies_to_remote_commands(state_dir):
    rail, factory, _ = bind_session(state_dir)

    ctx = bash(rail, "rm -rf /")

    assert ctx.inputs.tool_result.success is False
    assert "REMOTE_SAFETY" in ctx.inputs.tool_result.error
    assert factory.last.calls == []


def test_the_safety_check_is_skipped_for_local_lane(state_dir):
    rail, factory, _ = bind_session(state_dir)

    ctx = bash(rail, "@local rm -rf /")

    assert "_skip_tool" not in ctx.extra
    assert factory.last.calls == []
