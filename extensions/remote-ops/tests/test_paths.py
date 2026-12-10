# coding: utf-8
"""Path resolution and remote-only classification."""

from __future__ import annotations

import os

import pytest

from remote_ops.core.paths import (
    classify,
    expand_remote_home,
    is_local_path,
    relative_to_root,
    resolve_remote_path,
)


def test_relative_path_joins_cwd():
    resolved = resolve_remote_path("src/app.py", remote_root="/srv/app", cwd="/srv/app/src")
    assert resolved == "/srv/app/src/src/app.py"


def test_relative_path_joins_root_when_no_cwd():
    assert resolve_remote_path("src/app.py", remote_root="/srv/app") == "/srv/app/src/app.py"


def test_absolute_path_is_kept():
    assert resolve_remote_path("/var/log/syslog", remote_root="/srv/app") == "/var/log/syslog"


def test_missing_path_means_cwd():
    assert resolve_remote_path(None, remote_root="/srv/app", cwd="/srv/app/sub") == "/srv/app/sub"
    assert resolve_remote_path(".", remote_root="/srv/app") == "/srv/app"


def test_dot_segments_are_normalised():
    assert resolve_remote_path("../b/./c", remote_root="/srv/app/deep") == "/srv/app/b/c"


def test_home_expansion():
    assert expand_remote_home("~/notes.md", "/home/deploy") == "/home/deploy/notes.md"
    assert expand_remote_home("~", "/home/deploy") == "/home/deploy"
    assert expand_remote_home("~/x", None) == "~/x"


def test_local_path_detection(tmp_path):
    root = str(tmp_path)
    inside = os.path.join(root, "pkg", "mod.py")
    assert is_local_path(inside, local_root=root) is True
    assert is_local_path(root, local_root=root) is True
    assert is_local_path(os.path.join(str(tmp_path.parent), "elsewhere"), local_root=root) is False
    assert is_local_path("pkg/mod.py", local_root=root) is False
    assert is_local_path(None, local_root=root) is False


def test_classify_forbids_local_paths_in_remote_only(tmp_path):
    plan = classify(
        os.path.join(str(tmp_path), "a.py"),
        remote_root="/srv/app",
        local_root=str(tmp_path),
        mode="remote_only",
    )
    assert plan.kind == "forbidden"
    assert "remote_only" in plan.reason


def test_classify_allows_local_paths_in_mirror_mode(tmp_path):
    plan = classify(
        os.path.join(str(tmp_path), "a.py"),
        remote_root="/srv/app",
        local_root=str(tmp_path),
        mode="mirror",
    )
    assert plan.kind == "remote"


def test_classify_resolves_remote_paths(tmp_path):
    plan = classify("pkg/a.py", remote_root="/srv/app", local_root=str(tmp_path))
    assert plan.kind == "remote"
    assert plan.path == "/srv/app/pkg/a.py"


def test_relative_to_root():
    assert relative_to_root("/srv/app/pkg/a.py", "/srv/app") == "pkg/a.py"
    assert relative_to_root("/etc/passwd", "/srv/app") == "/etc/passwd"
    assert relative_to_root("/srv/app", "/srv/app") == "."
