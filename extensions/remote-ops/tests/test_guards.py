# coding: utf-8
"""Guards that decide what counts as a local path."""

from __future__ import annotations

import os

import remote_ops.core.guards as guards


def test_env_override_pins_the_local_root(tmp_path, monkeypatch):
    monkeypatch.setenv(guards.ENV_LOCAL_ROOT, str(tmp_path))
    assert guards.local_project_root() == os.path.abspath(str(tmp_path))


def test_is_inside_accepts_the_root_itself(tmp_path):
    assert guards.is_inside(str(tmp_path), str(tmp_path)) is True


def test_is_inside_accepts_children(tmp_path):
    child = tmp_path / "a" / "b.py"
    assert guards.is_inside(str(child), str(tmp_path)) is True


def test_is_inside_rejects_siblings(tmp_path):
    sibling = tmp_path.parent / "other"
    assert guards.is_inside(str(sibling), str(tmp_path)) is False


def test_is_inside_without_a_root_is_false(tmp_path):
    assert guards.is_inside(str(tmp_path), None) is False


def test_local_file_exists_checks_the_filesystem(tmp_path):
    real = tmp_path / "a.txt"
    real.write_text("x", encoding="utf-8")
    assert guards.local_file_exists(str(real)) is True
    assert guards.local_file_exists(str(tmp_path / "missing.txt")) is False
    assert guards.local_file_exists("relative.txt") is False
    assert guards.local_file_exists(None) is False
