# coding: utf-8
"""The bash lane: redirection, substitution and failure handling."""

from __future__ import annotations

import json

from fakes import FakeFactory
from support import bind_session, build_ctx, run_hook

from remote_ops.core.errors import ConnectionFailed, RemoteTimeout
from remote_ops.core.inventory import Inventory
from remote_ops.core.service import RemoteOpsService, set_service
from remote_ops.core.transport import ExecResult
from remote_ops.rails.remote_ops_rail import RemoteOpsRail


def test_rail_declares_the_tool_call_hooks():
    callbacks = RemoteOpsRail().get_callbacks()
    assert callbacks, "rail must expose at least one callback"


def test_unbound_session_is_left_alone(state_dir):
    factory = FakeFactory()
    set_service(RemoteOpsService(inventory=Inventory().load(), transport_factory=factory))
    rail = RemoteOpsRail()
    ctx = build_ctx()

    run_hook(rail, ctx)

    assert "_skip_tool" not in ctx.extra
    assert ctx.inputs.tool_result is None
    assert factory.created == []


def test_command_runs_on_the_remote_host(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(args={"command": "uname -a"})

    run_hook(rail, ctx)

    assert factory.last.calls[-1]["command"] == "uname -a"
    assert factory.last.calls[-1]["cwd"] == "/srv/app"


def test_result_is_substituted_and_tool_is_skipped(state_dir):
    rail, _, _ = bind_session(
        state_dir,
        handler=lambda command, cwd: ExecResult(exit_status=0, stdout="file.txt", pwd=cwd),
    )
    ctx = build_ctx()

    run_hook(rail, ctx)

    assert ctx.extra["_skip_tool"] is True
    assert ctx.inputs.tool_result.success is True
    assert "exit=0" in ctx.inputs.tool_result.data["content"]
    assert "file.txt" in ctx.inputs.tool_result.data["content"]
    assert ctx.inputs.tool_msg.tool_call_id == "call-1"
    assert ctx.inputs.tool_msg.content == ctx.inputs.tool_result.data["content"]


def test_workdir_is_resolved_against_remote_root(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(args={"command": "ls", "workdir": "src"})

    run_hook(rail, ctx)

    assert factory.last.calls[-1]["cwd"] == "/srv/app/src"


def test_json_string_arguments_are_parsed(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(args=json.dumps({"command": "pwd"}))

    run_hook(rail, ctx)

    assert factory.last.calls[-1]["command"] == "pwd"


def test_timeout_argument_is_forwarded(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(args={"command": "sleep 1", "timeout": 5})

    run_hook(rail, ctx)

    assert factory.last.calls[-1]["timeout"] == 5.0


def test_env_argument_is_forwarded(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(args={"command": "make", "env": {"MODE": "release"}})

    run_hook(rail, ctx)

    assert factory.last.calls[-1]["env"] == {"MODE": "release"}


def test_nonzero_exit_is_reported_as_failure(state_dir):
    rail, _, _ = bind_session(
        state_dir,
        handler=lambda command, cwd: ExecResult(exit_status=2, stderr="boom", pwd=cwd),
    )
    ctx = build_ctx()

    run_hook(rail, ctx)

    assert ctx.inputs.tool_result.success is False
    assert "boom" in ctx.inputs.tool_result.error
    assert "exit=2" in ctx.inputs.tool_result.error


def test_blocked_command_never_reaches_the_host(state_dir, monkeypatch):
    rail, factory, _ = bind_session(state_dir)
    monkeypatch.setattr(
        "remote_ops.rails.remote_ops_rail.check_command_safety",
        lambda command: "refusing to remove the filesystem root",
    )
    ctx = build_ctx(args={"command": "rm -rf /"})

    run_hook(rail, ctx)

    assert factory.last.calls == []
    assert ctx.inputs.tool_result.success is False
    assert "REMOTE_SAFETY" in ctx.inputs.tool_result.error


def test_powershell_is_refused(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(tool_name="powershell", args={"command": "Get-ChildItem"})

    run_hook(rail, ctx)

    assert factory.last.calls == []
    assert "REMOTE_ONLY" in ctx.inputs.tool_result.error


def test_timeout_is_reported(state_dir):
    def boom(command, cwd):
        raise RemoteTimeout("too slow")

    rail, _, _ = bind_session(state_dir, handler=boom)
    ctx = build_ctx()

    run_hook(rail, ctx)

    assert "REMOTE_TIMEOUT" in ctx.inputs.tool_result.error


def test_connection_failure_is_reported(state_dir):
    def boom(command, cwd):
        raise ConnectionFailed("connection reset")

    rail, _, _ = bind_session(state_dir, handler=boom)
    ctx = build_ctx()

    run_hook(rail, ctx)

    assert "REMOTE_UNAVAILABLE" in ctx.inputs.tool_result.error
    assert ctx.inputs.tool_result.data["unreachable"] is True


def test_unexpected_error_is_contained(state_dir):
    def boom(command, cwd):
        raise ValueError("unexpected")

    rail, _, _ = bind_session(state_dir, handler=boom)
    ctx = build_ctx()

    run_hook(rail, ctx)

    assert "REMOTE_ERROR" in ctx.inputs.tool_result.error


def test_agent_state_tools_are_not_intercepted(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(tool_name="todo_create", args={"content": "write the report"})

    run_hook(rail, ctx)

    assert "_skip_tool" not in ctx.extra
    assert factory.last.calls == []


def test_empty_command_is_rejected_without_running_locally(state_dir):
    rail, factory, _ = bind_session(state_dir)
    ctx = build_ctx(args={"command": "   "})

    run_hook(rail, ctx)

    assert factory.last.calls == []
    assert ctx.inputs.tool_result.success is False
    assert "non-empty command" in ctx.inputs.tool_result.error


def test_command_is_echoed_in_the_payload(state_dir):
    rail, _, _ = bind_session(state_dir)
    ctx = build_ctx(args={"command": "git status"})

    run_hook(rail, ctx)

    data = ctx.inputs.tool_result.data
    assert data["command"] == "git status"
    assert data["remote_target"] == "deploy@10.0.0.5:22"
    assert data["remote_cwd"] == "/srv/app"


def test_rail_uninit_drops_the_agent():
    rail = RemoteOpsRail()
    agent = object()
    rail.init(agent)
    assert rail._agent is agent
    rail.uninit(agent)
    assert rail._agent is None
