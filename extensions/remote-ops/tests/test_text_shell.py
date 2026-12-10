# coding: utf-8
"""Output clipping and shell script wrapping."""

from __future__ import annotations

from remote_ops.core.shell import (
    CD_FAILED_EXIT,
    build_exec_script,
    quote_path,
    split_pwd_marker,
)
from remote_ops.core.text import truncate_text


def test_short_text_is_untouched():
    text, truncated = truncate_text("hello", 100)
    assert text == "hello"
    assert truncated is False


def test_long_text_keeps_head_and_tail():
    payload = "A" * 1000 + "B" * 1000
    text, truncated = truncate_text(payload, 200)
    assert truncated is True
    assert text.startswith("A")
    assert text.endswith("B")
    assert "[truncated" in text
    assert len(text) < len(payload)


def test_zero_limit_disables_clipping():
    text, truncated = truncate_text("payload", 0)
    assert (text, truncated) == ("payload", False)


def test_script_wraps_command_with_cwd_and_markers():
    script, start, end = build_exec_script("ls -la", cwd="/srv/app", nonce="abc123")
    assert "cd /srv/app || exit 97" in script
    assert "ls -la" in script
    assert start in script
    assert end in script
    assert start == "@@ROPabc123S@@"
    assert str(CD_FAILED_EXIT) in script


def test_script_exports_env_before_command():
    script, _, _ = build_exec_script("pwd", env={"FOO": "a b"}, nonce="n1")
    assert "export FOO='a b'" in script
    assert script.index("export") < script.index("pwd")


def test_script_omits_cd_when_no_cwd():
    script, _, _ = build_exec_script("pwd", nonce="n2")
    assert "cd " not in script


def test_script_preserves_exit_status():
    script, _, _ = build_exec_script("false", nonce="n3")
    assert "__rop_rc=$?" in script
    assert "exit $__rop_rc" in script


def test_marker_extraction():
    stdout = "output line\n@@ROPS@@/srv/app@@ROPE@@"
    clean, pwd = split_pwd_marker(stdout, "@@ROPS@@", "@@ROPE@@")
    assert clean == "output line\n"
    assert pwd == "/srv/app"


def test_marker_absent_returns_none_pwd():
    clean, pwd = split_pwd_marker("plain output", "@@ROPS@@", "@@ROPE@@")
    assert clean == "plain output"
    assert pwd is None


def test_partial_marker_is_dropped():
    clean, pwd = split_pwd_marker("output\n@@ROPS@@/srv", "@@ROPS@@", "@@ROPE@@")
    assert clean == "output\n"
    assert pwd is None


def test_quote_path_handles_spaces():
    assert quote_path("/tmp/a b") == "'/tmp/a b'"
