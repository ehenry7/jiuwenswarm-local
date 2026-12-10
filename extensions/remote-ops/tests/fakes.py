# coding: utf-8
"""In-memory transport used by the tests.

No socket is ever opened. The fake answers commands from a scripted handler and
backs the file operations with a dict, so the whole tool surface can be tested
without a target host.
"""

from __future__ import annotations

import posixpath
from typing import Any, Callable

from remote_ops.core.errors import RemotePathError
from remote_ops.core.target import RemoteTarget
from remote_ops.core.transport import ExecResult, Transport

DEFAULT_PROBE = {
    "os": "Linux",
    "arch": "aarch64",
    "user": "deploy",
    "home": "/home/deploy",
    "shell": "/bin/bash",
    "has_rg": True,
    "has_git": True,
    "python": "/usr/bin/python3",
    "rg_path": "/usr/bin/rg",
    "git_path": "/usr/bin/git",
}


class MemoryFS:
    """A tiny in-memory POSIX filesystem for the fake transport."""

    def __init__(self, files: dict[str, str | bytes] | None = None) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/"}
        for path, content in (files or {}).items():
            self.put(path, content)

    # -- helpers ----------------------------------------------------------

    def _add_parents(self, path: str) -> None:
        parent = posixpath.dirname(path)
        while parent and parent not in self.dirs:
            self.dirs.add(parent)
            parent = posixpath.dirname(parent)

    def put(self, path: str, content: str | bytes) -> None:
        """Create or replace a file."""
        self._add_parents(path)
        self.files[path] = content.encode("utf-8") if isinstance(content, str) else content

    def get(self, path: str) -> str:
        """Return a file's text, raising when absent."""
        return self.files[path].decode("utf-8")

    # -- transport surface ------------------------------------------------

    def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        if path not in self.files:
            raise RemotePathError(f"{path}: no such file", not_found=True)
        data = self.files[path]
        return data[:max_bytes] if max_bytes else data

    def write_bytes(self, path: str, data: bytes) -> int:
        self.put(path, data)
        return len(data)

    def stat(self, path: str) -> dict[str, Any] | None:
        if path in self.files:
            return {"size": len(self.files[path]), "mtime": 0.0, "is_dir": False}
        if path in self.dirs:
            return {"size": 0, "mtime": 0.0, "is_dir": True}
        return None

    def listdir(self, path: str) -> list[dict[str, Any]]:
        if path not in self.dirs:
            if path in self.files:
                raise RemotePathError(f"{path}: not a directory", not_found=False)
            raise RemotePathError(f"{path}: no such directory", not_found=True)
        prefix = path.rstrip("/") + "/"
        names: dict[str, dict[str, Any]] = {}
        for directory in self.dirs:
            if directory == path or not directory.startswith(prefix):
                continue
            child = directory[len(prefix) :]
            if "/" in child:
                continue
            names[child] = {"name": child, "size": 0, "is_dir": True}
        for filename, content in self.files.items():
            if not filename.startswith(prefix):
                continue
            child = filename[len(prefix) :]
            if "/" in child:
                continue
            names[child] = {"name": child, "size": len(content), "is_dir": False}
        return list(names.values())

    def mkdirs(self, path: str) -> None:
        self._add_parents(posixpath.join(path, "x"))
        self.dirs.add(path)

    def remove(self, path: str) -> None:
        if path not in self.files:
            raise RemotePathError(f"{path}: no such file", not_found=True)
        del self.files[path]


class FakeTransport(Transport):
    """A transport that records calls and replays scripted results."""

    def __init__(
        self,
        target: RemoteTarget,
        password: str | None = None,
        *,
        handler: Callable[[str, str | None], ExecResult] | None = None,
        probe: dict[str, Any] | None = None,
        files: dict[str, str | bytes] | None = None,
    ) -> None:
        self.target = target
        self.password = password
        self.calls: list[dict[str, Any]] = []
        self.closed = False
        self.fs = MemoryFS(files)
        self._handler = handler
        self._probe = dict(probe or DEFAULT_PROBE)
        self.probe_calls = 0
        self.read_calls = 0

    async def exec(
        self,
        command: str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
    ) -> ExecResult:
        self.calls.append({"command": command, "cwd": cwd, "timeout": timeout, "env": env})
        if self._handler is not None:
            result = self._handler(command, cwd)
            if not result.command:
                return ExecResult(
                    exit_status=result.exit_status,
                    stdout=result.stdout,
                    stderr=result.stderr,
                    pwd=result.pwd,
                    stdout_truncated=result.stdout_truncated,
                    stderr_truncated=result.stderr_truncated,
                    command=command,
                )
            return result
        if command.startswith("test -d"):
            return ExecResult(exit_status=0, pwd=cwd, command=command)
        return ExecResult(exit_status=0, stdout=f"ran: {command}", pwd=cwd, command=command)

    async def probe(self) -> dict[str, Any]:
        self.probe_calls += 1
        return dict(self._probe)

    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        self.read_calls += 1
        return self.fs.read_bytes(path, max_bytes=max_bytes)

    async def write_bytes(self, path: str, data: bytes) -> int:
        return self.fs.write_bytes(path, data)

    async def stat(self, path: str) -> dict[str, Any] | None:
        return self.fs.stat(path)

    async def listdir(self, path: str) -> list[dict[str, Any]]:
        return self.fs.listdir(path)

    async def mkdirs(self, path: str) -> None:
        self.fs.mkdirs(path)

    async def remove(self, path: str) -> None:
        self.fs.remove(path)

    async def close(self) -> None:
        self.closed = True


class FakeFactory:
    """Records every transport the service creates."""

    def __init__(
        self,
        *,
        handler=None,
        probe=None,
        files: dict[str, str | bytes] | None = None,
        fail: Exception | None = None,
    ) -> None:
        self.created: list[FakeTransport] = []
        self._handler = handler
        self._probe = probe
        self._files = files
        self._fail = fail

    def __call__(self, target: RemoteTarget, password: str | None = None) -> FakeTransport:
        if self._fail is not None:
            raise self._fail
        transport = FakeTransport(
            target,
            password,
            handler=self._handler,
            probe=self._probe,
            files=self._files,
        )
        self.created.append(transport)
        return transport

    @property
    def last(self) -> FakeTransport:
        assert self.created, "no transport was created"
        return self.created[-1]
