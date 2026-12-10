# coding: utf-8
"""POSIX shell script construction and result marker parsing.

Every remote exec is a *fresh* shell: there is no persistent session on the
target, so the working directory and environment are re-established per call.
The script therefore ends with a marker that echoes ``$PWD`` back, which lets
the caller track directory changes across calls.
"""

from __future__ import annotations

import shlex
import secrets

#: Exit status used when the requested working directory does not exist.
CD_FAILED_EXIT = 97


def build_exec_script(
    command: str,
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    nonce: str | None = None,
) -> tuple[str, str, str]:
    """Wrap ``command`` into a self-reporting shell script.

    Args:
        command: The user command, passed through untouched.
        cwd: Directory to enter first. When it cannot be entered the script
            exits with :data:`CD_FAILED_EXIT` instead of running the command in
            the wrong place.
        env: Extra environment variables exported before the command.
        nonce: Marker nonce. Generated when omitted; tests pass it explicitly.

    Returns:
        ``(script, start_marker, end_marker)``. The markers bracket the final
        working directory in the script's stdout.
    """
    token = nonce or secrets.token_hex(6)
    start = f"@@ROP{token}S@@"
    end = f"@@ROP{token}E@@"

    lines: list[str] = []
    if env:
        exports = " ".join(f"{key}={shlex.quote(str(value))}" for key, value in sorted(env.items()))
        lines.append(f"export {exports}")
    if cwd:
        lines.append(f"cd {shlex.quote(cwd)} || exit {CD_FAILED_EXIT}")
    lines.append(command)
    lines.append("__rop_rc=$?")
    lines.append(f"printf '%s%s%s' {shlex.quote(start)} \"$PWD\" {shlex.quote(end)}")
    lines.append("exit $__rop_rc")
    return "\n".join(lines), start, end


def split_pwd_marker(stdout: str, start: str, end: str) -> tuple[str, str | None]:
    """Remove the working-directory marker from ``stdout``.

    Args:
        stdout: Raw stdout of the wrapped script.
        start: Start marker returned by :func:`build_exec_script`.
        end: End marker returned by :func:`build_exec_script`.

    Returns:
        ``(clean_stdout, pwd)``. ``pwd`` is ``None`` when the marker is absent,
        which happens when the command exited early (``set -e``, explicit
        ``exit``, or a signal).
    """
    start_at = stdout.rfind(start)
    if start_at < 0:
        return stdout, None
    end_at = stdout.find(end, start_at + len(start))
    if end_at < 0:
        # Partial marker: the stream was cut. Drop the dangling fragment.
        return stdout[:start_at], None
    pwd = stdout[start_at + len(start) : end_at]
    return stdout[:start_at] + stdout[end_at + len(end) :], pwd


def quote_path(path: str) -> str:
    """Quote ``path`` for safe interpolation into a POSIX shell command."""
    return shlex.quote(path)
