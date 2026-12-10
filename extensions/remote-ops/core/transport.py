# coding: utf-8
"""Transport layer: how a command actually reaches the remote machine.

``Transport`` is the seam the tests replace. Production uses
:class:`AsyncSshTransport` (asyncssh, already a dependency of the runtime);
tests use an in-memory implementation, so no socket is ever opened by the test
suite.
"""

from __future__ import annotations

import abc
import asyncio
import posixpath
import time
from dataclasses import dataclass, field
from typing import Any

from .errors import ConnectionFailed, RemotePathError, RemoteTimeout, TransportError
from .shell import build_exec_script, split_pwd_marker
from .target import RemoteTarget
from .text import DEFAULT_OUTPUT_LIMIT, truncate_text

#: Default per-command deadline, matching the harness bash tool budget.
DEFAULT_TIMEOUT = 300.0

#: Environment variables inherited by every remote command.
_SAFE_ENV_KEYS = ("LANG", "LC_ALL", "TERM")

PROBE_SCRIPT = "\n".join(
    [
        "printf 'os=%s\\n' \"$(uname -s 2>/dev/null)\"",
        "printf 'arch=%s\\n' \"$(uname -m 2>/dev/null)\"",
        "printf 'user=%s\\n' \"$(id -un 2>/dev/null)\"",
        "printf 'home=%s\\n' \"$HOME\"",
        "printf 'shell=%s\\n' \"$SHELL\"",
        "printf 'rg=%s\\n' \"$(command -v rg 2>/dev/null)\"",
        "printf 'git=%s\\n' \"$(command -v git 2>/dev/null)\"",
        "printf 'python=%s\\n' \"$(command -v python3 2>/dev/null)\"",
    ]
)


@dataclass(frozen=True)
class ExecResult:
    """Outcome of one remote command."""

    exit_status: int
    stdout: str = ""
    stderr: str = ""
    pwd: str | None = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    duration_ms: int = 0
    command: str = ""

    @property
    def ok(self) -> bool:
        """True when the command exited with status 0."""
        return self.exit_status == 0


def parse_probe(text: str) -> dict[str, Any]:
    """Parse ``key=value`` lines produced by :data:`PROBE_SCRIPT`.

    Missing keys are reported as ``None`` rather than raising: a trimmed-down
    target (busybox, restricted shell) still yields a usable capability map.
    """
    raw: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key:
            raw[key] = value.strip()

    def _flag(name: str) -> bool:
        return bool(raw.get(name))

    return {
        "os": raw.get("os") or None,
        "arch": raw.get("arch") or None,
        "user": raw.get("user") or None,
        "home": raw.get("home") or None,
        "shell": raw.get("shell") or "/bin/sh",
        "has_rg": _flag("rg"),
        "has_git": _flag("git"),
        "python": raw.get("python") or None,
        "rg_path": raw.get("rg") or None,
        "git_path": raw.get("git") or None,
    }


class Transport(abc.ABC):
    """Abstract remote command channel."""

    target: RemoteTarget

    @abc.abstractmethod
    async def exec(
        self,
        command: str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
    ) -> ExecResult:
        """Run ``command`` on the target and return its outcome."""

    @abc.abstractmethod
    async def probe(self) -> dict[str, Any]:
        """Return the target capability map."""

    @abc.abstractmethod
    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        """Read at most ``max_bytes`` from ``path``."""

    @abc.abstractmethod
    async def write_bytes(self, path: str, data: bytes) -> int:
        """Write ``data`` to ``path``, creating parent directories. Returns bytes written."""

    @abc.abstractmethod
    async def stat(self, path: str) -> dict[str, Any] | None:
        """Return ``{size, mtime, is_dir}`` for ``path``, or ``None`` when absent."""

    @abc.abstractmethod
    async def listdir(self, path: str) -> list[dict[str, Any]]:
        """Return ``[{name, size, is_dir}]`` for the direct children of ``path``."""

    @abc.abstractmethod
    async def mkdirs(self, path: str) -> None:
        """Create ``path`` and any missing parents."""

    @abc.abstractmethod
    async def remove(self, path: str) -> None:
        """Remove a single remote file."""

    @abc.abstractmethod
    async def close(self) -> None:
        """Release the underlying connection. Idempotent."""


@dataclass
class AsyncSshTransport(Transport):
    """SSH transport built on ``asyncssh``.

    The connection is opened lazily on first use and reused for the lifetime of
    the session binding.
    """

    target: RemoteTarget
    password: str | None = None
    connect_timeout: float = 30.0
    output_limit: int = DEFAULT_OUTPUT_LIMIT
    _conn: Any = field(default=None, init=False, repr=False)
    _sftp: Any = field(default=None, init=False, repr=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    async def _ensure_connected(self) -> Any:
        """Open the SSH connection once and cache it."""
        if self._conn is not None:
            return self._conn
        async with self._lock:
            if self._conn is not None:
                return self._conn
            try:
                import asyncssh  # imported lazily so import errors are local
            except ImportError as exc:  # pragma: no cover - dependency is present
                raise ConnectionFailed("asyncssh is not installed; cannot reach remote targets") from exc

            kwargs: dict[str, Any] = {
                "host": self.target.host,
                "port": self.target.port,
                "username": self.target.user,
                "connect_timeout": self.connect_timeout,
            }
            if self.target.key_path:
                kwargs["client_keys"] = [self.target.key_path]
            if self.password:
                kwargs["password"] = self.password
            if self.target.host_key_policy == "trust":
                kwargs["known_hosts"] = None

            try:
                self._conn = await asyncssh.connect(**kwargs)
            except (asyncssh.Error, OSError, ValueError) as exc:
                raise ConnectionFailed(f"cannot connect to {self.target.key}: {exc}") from exc
            return self._conn

    async def exec(
        self,
        command: str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
    ) -> ExecResult:
        """Run ``command`` over SSH and normalise the result."""
        conn = await self._ensure_connected()
        script, start, end = build_exec_script(command, cwd=cwd, env=env)
        started = time.monotonic()
        try:
            completed = await asyncio.wait_for(
                conn.run(script, check=False, encoding="utf-8", errors="replace"),
                timeout if timeout is not None else DEFAULT_TIMEOUT,
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise RemoteTimeout(
                f"remote command exceeded {timeout or DEFAULT_TIMEOUT}s on {self.target.key}"
            ) from exc
        except Exception as exc:  # asyncssh raises a broad family of errors here
            raise ConnectionFailed(f"remote command failed on {self.target.key}: {exc}") from exc

        duration_ms = int((time.monotonic() - started) * 1000)
        stdout, pwd = split_pwd_marker(completed.stdout or "", start, end)
        stdout, out_clipped = truncate_text(stdout, self.output_limit)
        stderr, err_clipped = truncate_text(completed.stderr or "", self.output_limit)
        return ExecResult(
            exit_status=int(completed.exit_status or 0),
            stdout=stdout,
            stderr=stderr,
            pwd=pwd,
            stdout_truncated=out_clipped,
            stderr_truncated=err_clipped,
            duration_ms=duration_ms,
            command=command,
        )

    async def probe(self) -> dict[str, Any]:
        """Collect a capability map for this target."""
        result = await self.exec(PROBE_SCRIPT, timeout=self.connect_timeout)
        if not result.ok and not result.stdout:
            raise TransportError(
                f"capability probe failed on {self.target.key} (exit {result.exit_status}): "
                f"{result.stderr.strip() or 'no output'}"
            )
        return parse_probe(result.stdout)

    # -- filesystem -------------------------------------------------------

    async def _sftp_client(self) -> Any:
        """Return a cached SFTP client, opening one on first use."""
        if self._sftp is not None:
            return self._sftp
        conn = await self._ensure_connected()
        try:
            self._sftp = await conn.start_sftp_client()
        except Exception as exc:  # asyncssh raises several concrete types here
            raise TransportError(f"cannot open SFTP on {self.target.key}: {exc}") from exc
        return self._sftp

    @staticmethod
    def _fs_error(exc: Exception, path: str) -> "RemotePathError":
        """Translate an SFTP error into a plugin error with a ``not_found`` flag."""
        code = getattr(exc, "code", None)
        name = type(exc).__name__
        missing = code == 2 or "NoSuchFile" in name
        return RemotePathError(f"{path}: {exc}", not_found=missing)

    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        """Read up to ``max_bytes`` from a remote file."""
        sftp = await self._sftp_client()
        try:
            async with sftp.open(path, "rb", encoding=None) as handle:
                return await handle.read(max_bytes if max_bytes else -1)
        except OSError as exc:
            raise self._fs_error(exc, path) from exc

    async def write_bytes(self, path: str, data: bytes) -> int:
        """Write ``data`` to a remote file, creating parent directories."""
        sftp = await self._sftp_client()
        parent = posixpath.dirname(path)
        if parent and parent != "/":
            try:
                await sftp.makedirs(parent, exist_ok=True)
            except OSError:
                # The directory already exists, or a race created it; the open
                # below is the authoritative check.
                pass
        try:
            async with sftp.open(path, "wb", encoding=None) as handle:
                await handle.write(data)
        except OSError as exc:
            raise self._fs_error(exc, path) from exc
        return len(data)

    async def stat(self, path: str) -> dict[str, Any] | None:
        """Return file metadata, or ``None`` when the path does not exist."""
        sftp = await self._sftp_client()
        try:
            attrs = await sftp.stat(path)
        except OSError as exc:
            wrapped = self._fs_error(exc, path)
            if wrapped.not_found:
                return None
            raise wrapped from exc
        mode = getattr(attrs, "permissions", None)
        is_dir = bool(mode & 0o040000) if isinstance(mode, int) else False
        return {
            "size": int(getattr(attrs, "size", 0) or 0),
            "mtime": float(getattr(attrs, "mtime", 0) or 0),
            "is_dir": is_dir,
        }

    async def listdir(self, path: str) -> list[dict[str, Any]]:
        """List the direct children of ``path``."""
        sftp = await self._sftp_client()
        try:
            entries = await sftp.readdir(path)
        except OSError as exc:
            raise self._fs_error(exc, path) from exc
        listing: list[dict[str, Any]] = []
        for entry in entries:
            name = entry.filename
            if name in (".", ".."):
                continue
            attrs = entry.attrs
            mode = getattr(attrs, "permissions", None)
            listing.append(
                {
                    "name": name,
                    "size": int(getattr(attrs, "size", 0) or 0),
                    "is_dir": bool(mode & 0o040000) if isinstance(mode, int) else False,
                }
            )
        return listing

    async def mkdirs(self, path: str) -> None:
        """Create ``path`` and any missing parents."""
        sftp = await self._sftp_client()
        try:
            await sftp.makedirs(path, exist_ok=True)
        except OSError as exc:
            info = await self.stat(path)
            if info is None or not info["is_dir"]:
                raise self._fs_error(exc, path) from exc

    async def remove(self, path: str) -> None:
        """Remove one remote file."""
        sftp = await self._sftp_client()
        try:
            await sftp.remove(path)
        except OSError as exc:
            raise self._fs_error(exc, path) from exc

    async def close(self) -> None:
        """Close the SSH connection if one is open."""
        sftp, self._sftp = self._sftp, None
        if sftp is not None:
            try:
                sftp.exit()
            except Exception:  # pragma: no cover - best-effort teardown
                pass
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            conn.close()
            await conn.wait_closed()
        except Exception:  # pragma: no cover - best-effort teardown
            pass
