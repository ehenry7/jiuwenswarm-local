# coding: utf-8
"""Rail-level behaviour of the redirected file tools."""

from __future__ import annotations

import asyncio
import os

from fakes import DEFAULT_PROBE, FakeFactory
from support import bind_session, build_ctx, run_hook

from remote_ops.core.transport import ExecResult
from remote_ops.rails.remote_ops_rail import RemoteOpsRail

FILES = {
    "/srv/app/README.md": "# demo\nfirst\nsecond\n",
    "/srv/app/src/main.py": "def main():\n    return 1\n",
    "/srv/app/src/util.py": "def helper():\n    return 2\n",
}


def call(rail, tool_name, args):
    """Run one tool call through the rail and return the context."""
    ctx = build_ctx(tool_name=tool_name, args=args)
    run_hook(rail, ctx)
    return ctx


# -- read_file ------------------------------------------------------------


def test_read_file_returns_numbered_content(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "read_file", {"file_path": "/srv/app/README.md"})

    content = ctx.inputs.tool_result.data["content"]
    assert "1| # demo" in content
    assert "3| second" in content
    assert ctx.inputs.tool_result.success is True


def test_read_file_honours_offset_and_limit(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "read_file", {"file_path": "/srv/app/README.md", "offset": 1, "limit": 1})

    content = ctx.inputs.tool_result.data["content"]
    assert "2| first" in content
    assert "second" not in content


def test_read_file_reports_a_missing_file(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "read_file", {"file_path": "/srv/app/absent.py"})

    assert ctx.inputs.tool_result.success is False
    assert "no such file" in ctx.inputs.tool_result.error


def test_read_file_requires_a_path(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "read_file", {"offset": 2})

    assert ctx.inputs.tool_result.success is False
    assert "path" in ctx.inputs.tool_result.error


def test_read_file_accepts_the_path_alias(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "read_text_file", {"path": "/srv/app/README.md"})

    assert ctx.inputs.tool_result.success is True
    assert "1| # demo" in ctx.inputs.tool_result.data["content"]


# -- write_file -----------------------------------------------------------


def test_write_file_creates_the_file_on_the_target(state_dir):
    rail, factory, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "write_file", {"file_path": "/srv/app/notes.md", "content": "hello\n"})

    assert ctx.inputs.tool_result.success is True
    assert "Created" in ctx.inputs.tool_result.data["content"]
    assert factory.last.fs.get("/srv/app/notes.md") == "hello\n"
    assert not os.path.exists("/srv/app/notes.md")


def test_write_file_overwrites_existing_content(state_dir):
    rail, factory, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "write_file", {"file_path": "/srv/app/README.md", "content": "replaced"})

    assert "Overwrote" in ctx.inputs.tool_result.data["content"]
    assert factory.last.fs.get("/srv/app/README.md") == "replaced"


def test_write_file_requires_content(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "write_file", {"file_path": "/srv/app/x.md"})

    assert ctx.inputs.tool_result.success is False
    assert "content" in ctx.inputs.tool_result.error


# -- edit_file ------------------------------------------------------------


def test_edit_file_applies_a_unique_replacement(state_dir):
    rail, factory, _ = bind_session(state_dir, files=FILES)

    ctx = call(
        rail,
        "edit_file",
        {"file_path": "/srv/app/src/main.py", "old_string": "return 1", "new_string": "return 42"},
    )

    assert ctx.inputs.tool_result.success is True
    assert "return 42" in factory.last.fs.get("/srv/app/src/main.py")


def test_edit_file_reports_an_ambiguous_match(state_dir):
    rail, factory, _ = bind_session(state_dir, files={"/srv/app/dup.py": "x\nx\n"})

    ctx = call(
        rail,
        "edit_file",
        {"file_path": "/srv/app/dup.py", "old_string": "x", "new_string": "y"},
    )

    assert ctx.inputs.tool_result.success is False
    assert "matches 2 times" in ctx.inputs.tool_result.error
    assert factory.last.fs.get("/srv/app/dup.py") == "x\nx\n"


def test_edit_file_creates_a_missing_file_for_an_empty_old_string(state_dir):
    rail, factory, _ = bind_session(state_dir, files=FILES)

    ctx = call(
        rail,
        "edit_file",
        {"file_path": "/srv/app/new.py", "old_string": "", "new_string": "print(1)\n"},
    )

    assert ctx.inputs.tool_result.success is True
    assert factory.last.fs.get("/srv/app/new.py") == "print(1)\n"


# -- glob and list_files --------------------------------------------------


def test_glob_returns_relative_matches(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "glob", {"pattern": "*.py"})

    content = ctx.inputs.tool_result.data["content"]
    assert "src/main.py" in content
    assert "src/util.py" in content
    assert "README.md" not in content


def test_glob_reports_no_matches(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "glob", {"pattern": "*.rs"})

    assert "No files matched" in ctx.inputs.tool_result.data["content"]


def test_list_files_renders_entries(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "list_files", {"path": "/srv/app"})

    content = ctx.inputs.tool_result.data["content"]
    assert "src/" in content
    assert "README.md" in content


# -- grep -----------------------------------------------------------------


def test_grep_prefers_ripgrep(state_dir):
    rail, factory, _ = bind_session(
        state_dir,
        files=FILES,
        handler=lambda command, cwd: ExecResult(exit_status=0, stdout="src/main.py:1:def main():", pwd=cwd),
    )

    ctx = call(rail, "grep", {"pattern": "def main"})

    assert factory.last.calls[-1]["command"].startswith("rg ")
    assert "src/main.py:1" in ctx.inputs.tool_result.data["content"]


def test_grep_falls_back_to_grep_without_ripgrep(state_dir):
    rail, factory, _ = bind_session(
        state_dir,
        files=FILES,
        probe={**DEFAULT_PROBE, "has_rg": False},
        handler=lambda command, cwd: ExecResult(exit_status=0, stdout="src/main.py:1:x", pwd=cwd),
    )

    call(rail, "grep", {"pattern": "x"})

    assert factory.last.calls[-1]["command"].startswith("grep ")


def test_grep_reports_no_matches(state_dir):
    rail, _, _ = bind_session(
        state_dir,
        files=FILES,
        handler=lambda command, cwd: ExecResult(exit_status=1, pwd=cwd),
    )

    ctx = call(rail, "grep", {"pattern": "nothing"})

    assert ctx.inputs.tool_result.success is True
    assert "No matches" in ctx.inputs.tool_result.data["content"]


def test_grep_failure_is_reported(state_dir):
    rail, _, _ = bind_session(
        state_dir,
        files=FILES,
        handler=lambda command, cwd: ExecResult(exit_status=2, stderr="bad regex", pwd=cwd),
    )

    ctx = call(rail, "grep", {"pattern": "("})

    assert ctx.inputs.tool_result.success is False
    assert "bad regex" in ctx.inputs.tool_result.error


def test_grep_paginates_output(state_dir):
    lines = "\n".join(f"f.py:{index}:hit" for index in range(1, 11))
    rail, _, _ = bind_session(
        state_dir,
        files=FILES,
        handler=lambda command, cwd: ExecResult(exit_status=0, stdout=lines, pwd=cwd),
    )

    ctx = call(rail, "grep", {"pattern": "hit", "head_limit": 3})

    content = ctx.inputs.tool_result.data["content"]
    assert content.count("hit") == 3


# -- create_terminal ------------------------------------------------------


def test_create_terminal_runs_the_command_remotely(state_dir):
    rail, factory, _ = bind_session(
        state_dir,
        files=FILES,
        handler=lambda command, cwd: ExecResult(exit_status=0, stdout="tests pass", pwd=cwd),
    )

    ctx = call(rail, "create_terminal", {"cmd": "pytest -q"})

    assert factory.last.calls[-1]["command"] == "pytest -q"
    data = ctx.inputs.tool_result.data
    assert data["terminal_id"].startswith("remote-")
    assert "tests pass" in data["content"]


# -- media staging --------------------------------------------------------


def test_media_read_is_staged_and_cleaned_up(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/logo.png": b"\x89PNG\r\n\x1a\n"})

    ctx = call(rail, "read_file", {"file_path": "/srv/app/logo.png"})

    staged = ctx.inputs.tool_args["file_path"]
    assert os.path.isfile(staged), "the media file must be staged for the local reader"
    assert ctx.inputs.tool_result is None, "a rewritten call must still run the original tool"
    assert "_skip_tool" not in ctx.extra

    asyncio.run(RemoteOpsRail().after_tool_call(ctx))

    assert not os.path.exists(staged), "the staged copy must be deleted afterwards"


def test_media_rewrite_keeps_the_other_arguments(state_dir):
    rail, _, _ = bind_session(state_dir, files={"/srv/app/doc.pdf": b"%PDF-1.4\n"})

    ctx = call(rail, "read_file", {"file_path": "/srv/app/doc.pdf", "pages": "1-3"})

    assert ctx.inputs.tool_args["pages"] == "1-3"
    assert ctx.inputs.tool_args["file_path"].endswith("doc.pdf")


def test_text_read_is_never_staged(state_dir):
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "read_file", {"file_path": "/srv/app/README.md"})

    assert ctx.extra.get("_remote_ops_cleanup") is None
    assert ctx.inputs.tool_result is not None
