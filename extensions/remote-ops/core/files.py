# coding: utf-8
"""High-level remote file operations shared by the tools and the rail.

These functions implement the *semantics* of the local file tools (line
windows, unique-match edits, bounded glob walks) on top of the transport, so a
redirected call behaves the way the model already expects.
"""

from __future__ import annotations

import fnmatch
import posixpath
import shlex
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from .errors import RemoteOpsError
from .transport import Transport

#: Matches the harness ``read_file`` limits so redirected reads behave the same.
MAX_READ_LINES = 2000
MAX_READ_BYTES = 256 * 1024

#: Directories never descended into by :func:`glob_paths`.
SKIP_DIRECTORIES = frozenset({".git", "__pycache__", ".mypy_cache", ".pytest_cache"})

#: Bounds that keep a glob from walking an entire filesystem.
MAX_GLOB_ENTRIES = 20_000
MAX_GLOB_DEPTH = 20


@dataclass(frozen=True)
class ReadResult:
    """A window of a text file."""

    text: str
    path: str
    total_lines: int
    start_line: int
    end_line: int
    truncated_bytes: bool

    @property
    def has_more(self) -> bool:
        """True when lines beyond the returned window exist."""
        return self.end_line < self.total_lines

    def render(self) -> str:
        """Render the window with original line numbers."""
        header = f"{self.path} — lines {self.start_line}-{self.end_line} of {self.total_lines}"
        if self.truncated_bytes:
            header += " (file larger than the read limit; total line count is approximate)"
        width = len(str(self.end_line))
        numbered = [
            f"{number:>{width}}| {line}"
            for number, line in enumerate(self.text.splitlines(), start=self.start_line)
        ]
        body = "\n".join(numbered) if numbered else "(empty)"
        footer = f"\n[... {self.total_lines - self.end_line} more lines; continue with offset={self.end_line}]"
        return f"{header}\n{body}" + (footer if self.has_more else "")


def decode_text(data: bytes, path: str) -> str:
    """Decode ``data`` as UTF-8, refusing obvious binary files.

    Raises:
        RemoteOpsError: The content looks binary.
    """
    if b"\x00" in data[:8192]:
        raise RemoteOpsError(f"{path} looks like a binary file; text tools cannot read it")
    return data.decode("utf-8", errors="replace")


async def read_text(
    transport: Transport,
    path: str,
    *,
    offset: int = 0,
    limit: int | None = None,
) -> ReadResult:
    """Read a line window from a remote text file.

    Args:
        transport: Live transport.
        path: Absolute remote path.
        offset: Number of leading lines to skip.
        limit: Maximum lines to return. Defaults to :data:`MAX_READ_LINES`.

    Raises:
        RemoteOpsError: The file is missing, unreadable, or binary.
    """
    data = await transport.read_bytes(path, max_bytes=MAX_READ_BYTES + 1)
    truncated_bytes = len(data) > MAX_READ_BYTES
    if truncated_bytes:
        data = data[:MAX_READ_BYTES]
    text = decode_text(data, path)
    lines = text.splitlines()

    start_index = max(0, int(offset or 0))
    max_lines = MAX_READ_LINES if limit is None else max(1, int(limit))
    window = lines[start_index : start_index + max_lines]
    start_line = start_index + 1 if lines else 0
    end_line = start_index + len(window)
    return ReadResult(
        text="\n".join(window),
        path=path,
        total_lines=len(lines),
        start_line=start_line,
        end_line=end_line,
        truncated_bytes=truncated_bytes,
    )


async def write_text(transport: Transport, path: str, content: str) -> dict[str, Any]:
    """Write ``content`` to ``path`` and report whether the file existed."""
    previous = await transport.stat(path)
    payload = content.encode("utf-8")
    written = await transport.write_bytes(path, payload)
    return {
        "path": path,
        "bytes": written,
        "created": previous is None,
        "overwritten": previous is not None,
    }


async def edit_text(
    transport: Transport,
    path: str,
    old_string: str,
    new_string: str,
    *,
    replace_all: bool = False,
) -> dict[str, Any]:
    """Replace ``old_string`` with ``new_string`` in a remote file.

    ``old_string`` must match exactly once unless ``replace_all`` is set. An
    empty ``old_string`` creates the file when it does not exist, matching the
    documented behaviour of the local ``edit_file`` tool.

    Raises:
        RemoteOpsError: No match, an ambiguous match, or an invalid request.
    """
    if old_string == "":
        existing = await transport.stat(path)
        if existing is None:
            written = await transport.write_bytes(path, new_string.encode("utf-8"))
            return {"path": path, "created": True, "occurrences": 0, "bytes": written}
        raise RemoteOpsError(
            f"{path} already exists; old_string must contain the text to replace"
        )

    data = await transport.read_bytes(path)
    text = decode_text(data, path)
    occurrences = text.count(old_string)
    if occurrences == 0:
        raise RemoteOpsError(f"old_string was not found in {path}")
    if occurrences > 1 and not replace_all:
        raise RemoteOpsError(
            f"old_string matches {occurrences} times in {path}; add more context or set replace_all=true"
        )

    updated = (
        text.replace(old_string, new_string)
        if replace_all
        else text.replace(old_string, new_string, 1)
    )
    written = await transport.write_bytes(path, updated.encode("utf-8"))
    return {
        "path": path,
        "created": False,
        "occurrences": occurrences if replace_all else 1,
        "bytes": written,
    }


def format_listing(path: str, entries: list[dict[str, Any]], *, hidden_count: int = 0) -> str:
    """Render a directory listing for the model."""
    lines = [f"{path} ({len(entries)} entries)"]
    for entry in entries:
        if entry["is_dir"]:
            lines.append(f"  d {entry['name']}/")
        else:
            lines.append(f"  f {entry['name']} ({entry['size']} bytes)")
    if hidden_count:
        lines.append(f"  ({hidden_count} hidden entries omitted; pass show_hidden=true to include them)")
    return "\n".join(lines)


async def list_dir(
    transport: Transport,
    path: str,
    *,
    show_hidden: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """List a remote directory, hiding dotfiles unless asked.

    Returns:
        ``(visible_entries, hidden_count)``. Directories sort before files.
    """
    entries = await transport.listdir(path)
    hidden = [entry for entry in entries if entry["name"].startswith(".")]
    visible = entries if show_hidden else [entry for entry in entries if not entry["name"].startswith(".")]
    visible.sort(key=lambda entry: (not entry["is_dir"], entry["name"].lower()))
    return visible, len(hidden)


def _matches(relative: str, pattern: str) -> bool:
    """Match a relative path against a glob pattern, supporting ``**``.

    ``PurePosixPath.match`` anchors on the right, so ``*.py`` finds nested files
    (the convention the agent expects) while ``pkg/*.py`` stays scoped to that
    directory. ``fnmatch`` is only consulted for recursive patterns, where its
    ``*``-across-``/`` behaviour is what ``**`` means.
    """
    candidate = PurePosixPath(relative)
    try:
        if candidate.match(pattern):
            return True
    except ValueError:  # pragma: no cover - malformed pattern
        pass
    if "**" in pattern:
        return fnmatch.fnmatchcase(relative, pattern)
    return False


async def glob_paths(
    transport: Transport,
    pattern: str,
    root: str,
    *,
    max_entries: int = MAX_GLOB_ENTRIES,
    max_depth: int = MAX_GLOB_DEPTH,
) -> tuple[list[str], bool]:
    """Walk ``root`` and return relative paths matching ``pattern``.

    The walk is breadth-first with hard bounds on depth and entry count so a
    stray ``**`` cannot stall the session on a large tree.

    Returns:
        ``(matches, truncated)``. Matches are relative to ``root`` and sorted.
    """
    normalized = pattern.lstrip("/")
    matches: list[str] = []
    visited = 0
    truncated = False
    queue: list[tuple[str, int, str]] = [(root, 0, "")]

    while queue:
        directory, depth, prefix = queue.pop(0)
        try:
            entries = await transport.listdir(directory)
        except RemoteOpsError:
            continue
        for entry in entries:
            visited += 1
            if visited > max_entries:
                truncated = True
                queue.clear()
                break
            relative = f"{prefix}{entry['name']}"
            if entry["is_dir"]:
                if entry["name"] in SKIP_DIRECTORIES:
                    continue
                if depth + 1 <= max_depth:
                    queue.append((posixpath.join(directory, entry["name"]), depth + 1, f"{relative}/"))
                continue
            if _matches(relative, normalized):
                matches.append(relative)
    matches.sort()
    return matches, truncated


def build_grep_command(
    pattern: str,
    path: str,
    *,
    has_rg: bool,
    ignore_case: bool = False,
    glob: str | None = None,
    file_type: str | None = None,
    output_mode: str = "content",
    before: int | None = None,
    after: int | None = None,
    context: int | None = None,
    line_numbers: bool = True,
    multiline: bool = False,
) -> str:
    """Build the remote search command.

    ``ripgrep`` is preferred when the target has it: it respects ignore files and
    is substantially faster. GNU grep is the fallback.
    """
    if has_rg:
        parts = ["rg", "--no-heading", "--color", "never"]
        parts.append("--line-number" if line_numbers else "--no-line-number")
        if ignore_case:
            parts.append("--ignore-case")
        if multiline:
            parts.append("--multiline")
        if glob:
            parts.extend(["--glob", glob])
        if file_type:
            parts.extend(["--type", file_type])
        if output_mode == "files_with_matches":
            parts.append("--files-with-matches")
        elif output_mode == "count":
            parts.append("--count")
        if output_mode == "content":
            if context is not None:
                parts.extend(["--context", str(int(context))])
            else:
                if before is not None:
                    parts.extend(["--before-context", str(int(before))])
                if after is not None:
                    parts.extend(["--after-context", str(int(after))])
        parts.extend(["--regexp", pattern, "--", path])
        return " ".join(shlex.quote(token) for token in parts)

    parts = ["grep", "-R", "-E", "--binary-files=without-match"]
    parts.append("-n" if line_numbers else "-I")
    if ignore_case:
        parts.append("-i")
    if glob:
        parts.append(f"--include={glob}")
    if output_mode == "files_with_matches":
        parts.append("-l")
    elif output_mode == "count":
        parts.append("-c")
    elif output_mode == "content":
        if context is not None:
            parts.append(f"-C{int(context)}")
        else:
            if before is not None:
                parts.append(f"-B{int(before)}")
            if after is not None:
                parts.append(f"-A{int(after)}")
    parts.extend(["-e", pattern, path])
    return " ".join(shlex.quote(token) for token in parts)


def paginate_lines(text: str, *, head_limit: int | None, offset: int = 0) -> str:
    """Apply ``offset``/``head_limit`` to command output."""
    lines = text.splitlines()
    start = max(0, int(offset or 0))
    window = lines[start:]
    if head_limit is not None and head_limit > 0:
        window = window[:head_limit]
    return "\n".join(window)
