# coding: utf-8
"""Shared helpers for rail-level tests.

``bind_session`` wires a real ``RemoteOpsService`` to a fake transport so the
rail exercises its production path — dispatch, handlers, substitution — without
touching the network.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from fakes import DEFAULT_PROBE, FakeFactory

from openjiuwen.core.single_agent.rail.base import ToolCallInputs
from remote_ops.core.inventory import Inventory
from remote_ops.core.service import RemoteOpsService, set_service
from remote_ops.core.target import RemoteTarget
from remote_ops.rails.remote_ops_rail import RemoteOpsRail

SESSION_ID = "session-1"


class FakeSession:
    """Minimal stand-in for a harness session."""

    def __init__(self, session_id: str = SESSION_ID) -> None:
        self._session_id = session_id

    def get_session_id(self) -> str:
        return self._session_id


def build_ctx(
    tool_name: str = "bash",
    args: dict[str, Any] | None = None,
    session_id: str = SESSION_ID,
    call_id: str = "call-1",
):
    """Build a callback context around the real ``ToolCallInputs`` dataclass."""
    inputs = ToolCallInputs(
        tool_call=SimpleNamespace(id=call_id),
        tool_name=tool_name,
        tool_args=args if args is not None else {"command": "ls -la"},
        react_iteration=1,
    )
    return SimpleNamespace(inputs=inputs, extra={}, session=FakeSession(session_id))


def bind_session(
    state_dir,
    *,
    files: dict[str, str | bytes] | None = None,
    handler=None,
    probe: dict[str, Any] | None = None,
) -> tuple[RemoteOpsRail, FakeFactory, RemoteOpsService]:
    """Bind a session to a fake target and return a ready rail."""
    factory = FakeFactory(files=files, probe=probe or DEFAULT_PROBE)
    service = RemoteOpsService(inventory=Inventory().load(), transport_factory=factory)
    set_service(service)
    target = RemoteTarget(user="deploy", host="10.0.0.5", remote_root="/srv/app")
    asyncio.run(service.connect(target, session_id=SESSION_ID))
    factory.last.calls.clear()
    if handler is not None:
        factory.last._handler = handler
    return RemoteOpsRail(), factory, service


def run_hook(rail: RemoteOpsRail, ctx) -> None:
    """Invoke the rail's before-hook synchronously."""
    asyncio.run(rail.before_tool_call(ctx))
