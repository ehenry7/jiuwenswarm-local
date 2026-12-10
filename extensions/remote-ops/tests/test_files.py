# coding: utf-8
"""File primitives: reading windows, editing, globbing, listing, search."""

from __future__ import annotations

import asyncio

import pytest
from fakes import FakeTransport

from remote_ops.core import files
from remote_ops.core.errors import RemoteOpsError
from remote_ops.core.target import RemoteTarget


def transport(files_map: dict[str, str | bytes] | None = None) -> FakeTransport:
    target = RemoteTarget(user="deploy", host="h", remote_root="/srv/app")
    return FakeTransport(target, files=files_map)


def run(coro):
    return asyncio.run(coro)


# -- reading --------------------------------------------------------------


def test_read_returns_numbered_window():
    fs = {"README.md": "line1\nline2\nline3\nline4\n"}
    result = run(files.read_text(transport(fs), "README.md", offset=1, limit=2))

    assert result.start_line == 2
    assert result.end_line == 3
    assert result.total_lines == 4
    assert result.has_more is True
    rendered = result.render()
    assert "2| line2" in rendered
    assert "3| line3" in rendered
    assert "offset=3" in rendered


def test_read_reports_last_page_without_footer():
    result = run(files.read_text(transport({"a.txt": "x\ny\n"}), "a.txt"))
    assert result.has_more is False
    assert "continue with offset" not in result.render()


def test_read_offset_past_end_is_empty_not_an_error():
    result = run(files.read_text(transport({"a.txt": "x\ny\n"}), "a.txt", offset=99))
    assert result.text == ""
    assert result.has_more is False


def test_read_rejects_binary_content():
    with pytest.raises(RemoteOpsError) as excinfo:
        run(files.read_text(transport({"blob.bin": b"\x00\x01\x02"}), "blob.bin"))
    assert "binary" in str(excinfo.value)


def test_read_missing_file_reports_not_found():
    with pytest.raises(RemoteOpsError):
        run(files.read_text(transport({}), "absent.txt"))


# -- writing --------------------------------------------------------------


def test_write_reports_created():
    fake = transport({})
    written = run(files.write_text(fake, "/srv/app/new.py", "print(1)\n"))
    assert written["created"] is True
    assert written["overwritten"] is False
    assert fake.fs.get("/srv/app/new.py") == "print(1)\n"


def test_write_reports_overwritten():
    fake = transport({"/srv/app/a.py": "old"})
    written = run(files.write_text(fake, "/srv/app/a.py", "new"))
    assert written["created"] is False
    assert written["overwritten"] is True
    assert fake.fs.get("/srv/app/a.py") == "new"


def test_write_creates_parent_directories():
    fake = transport({})
    run(files.write_text(fake, "/srv/app/deep/pkg/x.py", "body"))
    assert "/srv/app/deep/pkg" in fake.fs.dirs


# -- editing --------------------------------------------------------------


def test_edit_replaces_a_unique_match():
    fake = transport({"/a.py": "x = 1\ny = 2\n"})
    edited = run(files.edit_text(fake, "/a.py", "y = 2", "y = 3"))
    assert edited["occurrences"] == 1
    assert fake.fs.get("/a.py") == "x = 1\ny = 3\n"


def test_edit_rejects_an_ambiguous_match():
    fake = transport({"/a.py": "dup\ndup\n"})
    with pytest.raises(RemoteOpsError) as excinfo:
        run(files.edit_text(fake, "/a.py", "dup", "solo"))
    assert "matches 2 times" in str(excinfo.value)
    assert fake.fs.get("/a.py") == "dup\ndup\n"


def test_edit_replace_all():
    fake = transport({"/a.py": "dup\ndup\n"})
    edited = run(files.edit_text(fake, "/a.py", "dup", "solo", replace_all=True))
    assert edited["occurrences"] == 2
    assert fake.fs.get("/a.py") == "solo\nsolo\n"


def test_edit_missing_old_string():
    fake = transport({"/a.py": "abc"})
    with pytest.raises(RemoteOpsError) as excinfo:
        run(files.edit_text(fake, "/a.py", "zzz", "yyy"))
    assert "not found" in str(excinfo.value)


def test_edit_creates_file_when_old_string_is_empty():
    fake = transport({})
    edited = run(files.edit_text(fake, "/srv/app/new.py", "", "hello\n"))
    assert edited["created"] is True
    assert fake.fs.get("/srv/app/new.py") == "hello\n"


def test_edit_refuses_empty_old_string_on_existing_file():
    fake = transport({"/a.py": "abc"})
    with pytest.raises(RemoteOpsError):
        run(files.edit_text(fake, "/a.py", "", "replacement"))


# -- listing and glob -----------------------------------------------------


def test_list_dir_hides_dotfiles_by_default():
    fs = {"/srv/app/a.py": "a", "/srv/app/.env": "secret", "/srv/app/sub/b.py": "b"}
    seen, hidden = run(files.list_dir(transport(fs), "/srv/app"))
    names = [entry["name"] for entry in seen]
    assert names == ["sub", "a.py"]
    assert seen[0]["is_dir"] is True
    assert hidden == 1


def test_list_dir_can_show_hidden():
    fs = {"/srv/app/.env": "secret"}
    seen, hidden = run(files.list_dir(transport(fs), "/srv/app", show_hidden=True))
    assert [entry["name"] for entry in seen] == [".env"]
    assert hidden == 1


def test_glob_matches_basenames_and_nested_paths():
    fs = {
        "/srv/app/main.py": "x",
        "/srv/app/pkg/mod.py": "x",
        "/srv/app/README.md": "x",
    }
    matches, truncated = run(files.glob_paths(transport(fs), "*.py", "/srv/app"))
    assert matches == ["main.py", "pkg/mod.py"]
    assert truncated is False


def test_glob_respects_directory_patterns():
    fs = {"/srv/app/pkg/mod.py": "x", "/srv/app/pkg/deep/x.py": "x"}
    matches, _ = run(files.glob_paths(transport(fs), "pkg/*.py", "/srv/app"))
    assert matches == ["pkg/mod.py"]


def test_glob_skips_git_directories():
    fs = {"/srv/app/.git/config.py": "x", "/srv/app/a.py": "x"}
    matches, _ = run(files.glob_paths(transport(fs), "*.py", "/srv/app"))
    assert matches == ["a.py"]


def test_glob_reports_the_entry_bound():
    fs = {f"/srv/app/f{index}.py": "x" for index in range(5)}
    matches, truncated = run(files.glob_paths(transport(fs), "*.py", "/srv/app", max_entries=2))
    assert truncated is True
    assert len(matches) <= 2


def test_format_listing_mentions_hidden_entries():
    fs = {"/srv/app/.env": "x", "/srv/app/a.py": "x"}
    entries, hidden = run(files.list_dir(transport(fs), "/srv/app"))
    text = files.format_listing("/srv/app", entries, hidden_count=hidden)
    assert "a.py" in text
    assert "hidden entries omitted" in text


# -- grep command building ------------------------------------------------


def test_grep_uses_ripgrep_when_available():
    command = files.build_grep_command("def main", "/srv/app", has_rg=True, ignore_case=True, glob="*.py")
    assert command.startswith("rg ")
    assert "--ignore-case" in command
    assert "--glob" in command
    assert "*.py" in command
    assert "def main" in command
    assert command.endswith("-- /srv/app")


def test_grep_falls_back_to_gnu_grep():
    command = files.build_grep_command("TODO", "/srv/app", has_rg=False, glob="*.ts")
    assert command.startswith("grep -R -E")
    assert "--include=" in command
    assert "*.ts" in command
    assert "TODO" in command


def test_grep_output_modes():
    assert "--files-with-matches" in files.build_grep_command("x", "/p", has_rg=True, output_mode="files_with_matches")
    assert "--count" in files.build_grep_command("x", "/p", has_rg=True, output_mode="count")
    assert "-l" in files.build_grep_command("x", "/p", has_rg=False, output_mode="files_with_matches")
    assert "-c" in files.build_grep_command("x", "/p", has_rg=False, output_mode="count")


def test_grep_context_flags():
    with_context = files.build_grep_command("x", "/p", has_rg=True, context=3)
    assert "--context 3" in with_context
    without_rg = files.build_grep_command("x", "/p", has_rg=False, before=2)
    assert "-B2" in without_rg


def test_paginate_lines():
    text = "\n".join(str(index) for index in range(10))
    assert files.paginate_lines(text, head_limit=3) == "0\n1\n2"
    assert files.paginate_lines(text, head_limit=2, offset=8) == "8\n9"
    assert files.paginate_lines(text, head_limit=0) == text
