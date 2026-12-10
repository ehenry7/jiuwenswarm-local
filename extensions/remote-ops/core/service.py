# coding: utf-8
"""Session-scoped orchestration: bindings, connection reuse, command routing.

The service is the only place that knows about *both* the inventory and live
transports. Tools call it to register a target; the rail calls it to run a
command on the target bound to the current session.
"""

from __future__ import annotations

import logging
import posixpath
from dataclasses import dataclass
from typing import Any, Callable

from .errors import ConnectionFailed, NotBound
from .inventory import Inventory
from .shell import quote_path
from .target import RemoteTarget
from .transport import DEFAULT_TIMEOUT, AsyncSshTransport, ExecResult, Transport

logger = logging.getLogger(__name__)

#: Signature of the transport factory. Replaced by tests to avoid sockets.
TransportFactory = Callable[..., Transport]


class RemoteOpsService:
    """Owns the inventory, the live transports and each session's remote cwd."""

    def __init__(
        self,
        inventory: Inventory | None = None,
        transport_factory: TransportFactory | None = None,
    ) -> None:
        self._inventory = inventory or Inventory()
        self._inventory.load()
        self._factory: TransportFactory = transport_factory or (lambda target, **kw: AsyncSshTransport(target, **kw))
        self._transports: dict[str, Transport] = {}
        self._passwords: dict[str, str] = {}
        self._cwd: dict[str, str] = {}

    # -- inventory views --------------------------------------------------

    @property
    def inventory(self) -> Inventory:
        """The backing inventory."""
        return self._inventory

    def binding(self, session_id: str | None) -> RemoteTarget | None:
        """Return the target bound to ``session_id``."""
        return self._inventory.binding(session_id)

    def require_binding(self, session_id: str | None) -> RemoteTarget:
        """Return the bound target or raise :class:`NotBound`."""
        target = self.binding(session_id)
        if target is None:
            raise NotBound("no remote target is bound to this session")
        return target

    def current_cwd(self, session_id: str | None, target: RemoteTarget) -> str:
        """Return the remote working directory tracked for this session."""
        return self._cwd.get(session_id or "") or target.remote_root

    # -- transport lifecycle ---------------------------------------------

    def transport_for(self, target: RemoteTarget, *, password: str | None = None) -> Transport:
        """Return a cached transport for ``target``, creating it on first use."""
        cached = self._transports.get(target.key)
        if cached is not None:
            return cached
        secret = password or self._passwords.get(target.key)
        transport = self._factory(target, password=secret)
        self._transports[target.key] = transport
        if password:
            self._passwords[target.key] = password
        return transport

    async def close(self, key: str | None = None) -> None:
        """Close one transport (or all of them) and forget its credentials."""
        keys = [key] if key else list(self._transports)
        for item in keys:
            transport = self._transports.pop(item, None)
            self._passwords.pop(item, None)
            if transport is None:
                continue
            try:
                await transport.close()
            except Exception as exc:  # noqa: BLE001 - teardown must not raise
                logger.warning("remote_ops: closing transport %s failed: %s", item, exc)

    async def aclose(self) -> None:
        """Close every transport. Used on shutdown and between tests."""
        await self.close()
        self._cwd.clear()

    # -- operations -------------------------------------------------------

    async def connect(
        self,
        target: RemoteTarget,
        *,
        session_id: str | None = None,
        password: str | None = None,
        verify_root: bool = True,
    ) -> dict[str, Any]:
        """Open the connection, probe capabilities, register and bind.

        Args:
            target: Target to reach.
            session_id: Session to bind. Registration happens regardless.
            password: Ephemeral password; never persisted by this method.
            verify_root: Check that ``remote_root`` exists on the target.

        Returns:
            Diagnostic dictionary describing what was found.

        Raises:
            ConnectionFailed: The host is unreachable or auth failed.
        """
        transport = self.transport_for(target, password=password)
        try:
            capabilities = await transport.probe()
        except Exception:
            await self.close(target.key)
            raise

        root = target.remote_root
        home = capabilities.get("home")
        if root.startswith("~") and home:
            root = root.replace("~", home, 1)
            target.remote_root = root

        root_exists = True
        if verify_root and root not in ("", "."):
            check = await transport.exec(f"test -d {quote_path(root)}", timeout=30)
            root_exists = check.ok

        target.capabilities = capabilities
        self._inventory.register(target, bind_session=session_id)
        if session_id:
            self._cwd[session_id] = root
        return {
            "capabilities": capabilities,
            "root": root,
            "root_exists": root_exists,
        }

    async def run(
        self,
        session_id: str | None,
        command: str,
        *,
        workdir: str | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
        target: RemoteTarget | None = None,
    ) -> tuple[RemoteTarget, ExecResult]:
        """Run ``command`` on the target bound to ``session_id``.

        The working directory is resolved against the session's tracked remote
        cwd, then updated from the ``$PWD`` marker so ``cd`` behaves like it
        does in a persistent local shell.

        Raises:
            NotBound: The session has no binding.
            ConnectionFailed: The transport failed.
        """
        bound = target or self.require_binding(session_id)
        cwd = self.resolve_workdir(session_id, bound, workdir)
        transport = self.transport_for(bound)
        result = await transport.exec(command, cwd=cwd, timeout=timeout or DEFAULT_TIMEOUT, env=env)
        if result.pwd:
            self._cwd[session_id or ""] = result.pwd
        return bound, result

    def resolve_workdir(self, session_id: str | None, target: RemoteTarget, workdir: str | None) -> str:
        """Resolve ``workdir`` against the tracked remote cwd."""
        base = self.current_cwd(session_id, target)
        if not workdir or workdir == ".":
            return base
        if workdir.startswith("~") or workdir.startswith("/"):
            return posixpath.normpath(workdir)
        if base in ("", "."):
            return posixpath.normpath(workdir)
        return posixpath.normpath(posixpath.join(base, workdir))


_SERVICE: RemoteOpsService | None = None


def get_service() -> RemoteOpsService:
    """Return the process-wide service, creating it on first use.

    The instance is a cache of connections and per-session cwd; durable state
    always lives in the inventory file, so recreating it loses nothing.
    """
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = RemoteOpsService()
    return _SERVICE


def set_service(service: RemoteOpsService | None) -> None:
    """Replace the process-wide service. Used by tools, rails and tests."""
    global _SERVICE
    _SERVICE = service


def reset_service() -> None:
    """Drop the cached service. Used between tests and on profile reload."""
    global _SERVICE
    _SERVICE = None


def binding_summary(target: RemoteTarget, cwd: str | None = None) -> str:
    """Render the one-line binding description injected into the prompt."""
    location = cwd or target.remote_root
    return f"{target.display} ({target.key}) at {location} [{target.mode}]"


def describe_unreachable(target: RemoteTarget, exc: Exception) -> str:
    """Wrap a connection error in a message that names the host."""
    if isinstance(exc, ConnectionFailed):
        return str(exc)
    return f"cannot reach {target.key}: {exc}"
