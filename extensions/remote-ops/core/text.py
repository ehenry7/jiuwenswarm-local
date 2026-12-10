# coding: utf-8
"""Output shaping helpers.

Remote command output can be arbitrarily large. The agent context is not, so
every exec result is clipped with a head/tail window that keeps both the start
(the command echo, first errors) and the end (the final failure), which is what
usually carries the diagnosis.
"""

from __future__ import annotations

DEFAULT_OUTPUT_LIMIT = 64 * 1024


def truncate_text(text: str, limit: int = DEFAULT_OUTPUT_LIMIT) -> tuple[str, bool]:
    """Clip ``text`` to roughly ``limit`` characters.

    The head and the tail are both preserved, because the tail usually holds the
    error that ended the command.

    Args:
        text: Raw text.
        limit: Maximum characters to keep.

    Returns:
        ``(text, truncated)`` where ``truncated`` reports whether anything was
        dropped.
    """
    if limit <= 0 or len(text) <= limit:
        return text, False
    head_len = limit // 2
    tail_len = limit - head_len
    removed = len(text) - limit
    marker = f"\n... [truncated {removed} chars] ...\n"
    return text[:head_len] + marker + text[-tail_len:], True


def indent_block(text: str, prefix: str = "  ") -> str:
    """Indent every non-empty line of ``text`` by ``prefix``."""
    return "\n".join(f"{prefix}{line}" if line else line for line in text.splitlines())
