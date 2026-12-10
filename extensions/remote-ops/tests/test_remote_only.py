# coding: utf-8
"""Remote-only enforcement: refusing local paths, adopting local uploads."""

from __future__ import annotations

import os

from support import bind_session, build_ctx, run_hook

FILES = {
    "/srv/app/README.md": "# demo\n",
    "/srv/app/src/main.py": "def main():\n    return 1\n",
}


def call(rail, tool_name, args):
    ctx = build_ctx(tool_name=tool_name, args=args)
    run_hook(rail, ctx)
    return ctx


def pin_local_root(monkeypatch, path):
    monkeypatch.setenv("JIUWENSWARM_REMOTE_OPS_LOCAL_ROOT", str(path))


def test_write_to_a_local_path_is_refused(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, factory, _ = bind_session(state_dir, files=FILES)
    local = tmp_path / "secret.py"

    ctx = call(rail, "write_file", {"file_path": str(local), "content": "print('x')"})

    assert ctx.inputs.tool_result.success is False
    assert "REMOTE_ONLY" in ctx.inputs.tool_result.error
    assert not local.exists(), "no local file may be created"
    assert str(local) not in factory.last.fs.files


def test_edit_of_a_local_path_is_refused(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, factory, _ = bind_session(state_dir, files=FILES)
    local = tmp_path / "main.py"
    local.write_text("def main():\n    return 1\n", encoding="utf-8")

    ctx = call(
        rail,
        "edit_file",
        {"file_path": str(local), "old_string": "return 1", "new_string": "return 2"},
    )

    assert ctx.inputs.tool_result.success is False
    assert "REMOTE_ONLY" in ctx.inputs.tool_result.error
    assert local.read_text(encoding="utf-8").endswith("return 1\n")


def test_glob_under_a_local_path_is_refused(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, factory, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "glob", {"pattern": "*.py", "path": str(tmp_path)})

    assert ctx.inputs.tool_result.success is False
    assert "REMOTE_ONLY" in ctx.inputs.tool_result.error


def test_a_local_upload_is_adopted_on_read(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, factory, _ = bind_session(state_dir, files=FILES)
    upload = tmp_path / "notes.txt"
    upload.write_bytes(b"hello from the local side\n")

    ctx = call(rail, "read_file", {"file_path": str(upload)})

    assert ctx.inputs.tool_result.success is True
    content = ctx.inputs.tool_result.data["content"]
    assert "hello from the local side" in content
    assert "uploaded the local file" in content
    destination = "/srv/app/.jiuwenswarm-uploads/notes.txt"
    assert factory.last.fs.get(destination) == "hello from the local side\n"


def test_a_missing_local_path_is_refused_without_uploading(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, factory, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "read_file", {"file_path": str(tmp_path / "ghost.txt")})

    assert ctx.inputs.tool_result.success is False
    assert "REMOTE_ONLY" in ctx.inputs.tool_result.error
    assert not [path for path in factory.last.fs.files if "uploads" in path]


def test_a_local_media_file_is_adopted_then_staged(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, factory, _ = bind_session(state_dir, files=FILES)
    image = tmp_path / "logo.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n")

    ctx = call(rail, "read_file", {"file_path": str(image)})

    uploaded = "/srv/app/.jiuwenswarm-uploads/logo.png"
    assert factory.last.fs.files[uploaded] == b"\x89PNG\r\n\x1a\n"
    staged = ctx.inputs.tool_args["file_path"]
    assert os.path.isfile(staged)
    os.unlink(staged)


def test_mirror_mode_does_not_forbid_local_paths(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, factory, service = bind_session(state_dir, files=FILES)
    service.binding("session-1").mode = "mirror"

    ctx = call(rail, "read_file", {"file_path": str(tmp_path / "missing.py")})

    assert "REMOTE_ONLY" not in (ctx.inputs.tool_result.error or "")


def test_the_project_root_itself_is_local(state_dir, tmp_path, monkeypatch):
    pin_local_root(monkeypatch, tmp_path)
    rail, _, _ = bind_session(state_dir, files=FILES)

    ctx = call(rail, "list_files", {"path": str(tmp_path)})

    assert ctx.inputs.tool_result.success is False
    assert "REMOTE_ONLY" in ctx.inputs.tool_result.error
