# coding: utf-8
"""``remote_targets`` — inspect and manage the remote target inventory.

The inventory is written by the plugin itself whenever a host is reached or named in a
command, which is what keeps the web UI list in sync with reality. This tool is the
manual side of the same record: list what is known, switch the session's binding,
or forget a target and its stored credential.
"""

from __future__ import annotations

import logging
from typing import Any

from openjiuwen.core.foundation.tool import Tool, ToolCard, ToolOutput

from ..core.credentials import get_vault
from ..core.errors import InvalidReference, RemoteOpsError
from ..core.reference import parse_reference
from ..core.service import get_service
from ..core.target import RemoteTarget

logger = logging.getLogger(__name__)

#: Supported actions, in the order the tool description lists them.
ACTIONS = ("list", "bind", "forget")

DESCRIPTION = (
    "List, bind or forget remote machines known to remote_ops. "
    "Use action='list' to show every recorded target and which one this session uses; "
    "action='bind' to switch the current session to an already known target; "
    "action='forget' to remove a target and its stored password. "
    "Connecting to a new host is done with remote_connect, not with this tool."
)


def _payload(inputs: Any) -> dict[str, Any]:
    """Return the tool arguments as a dict."""
    if isinstance(inputs, dict):
        return dict(inputs)
    return {}


def _session_id(kwargs: dict[str, Any]) -> str | None:
    """Return the calling session's id, if any."""
    session = kwargs.get("session")
    getter = getattr(session, "get_session_id", None)
    if callable(getter):
        return getter()
    return None


def render_target(target: RemoteTarget, *, current: bool, cwd: str | None = None) -> str:
    """Render one target as a single line."""
    marker = "*" if current else "-"
    location = cwd or target.remote_root
    return (
        f"{marker} {target.name} [{target.key}] root={location} "
        f"status={target.status} via={target.via} mode={target.mode}"
    )


def render_list(service, session_id: str | None) -> str:
    """Render the whole inventory."""
    targets = service.inventory.targets()
    if not targets:
        return "No remote targets are known yet. Use remote_connect to reach one."
    bound = service.inventory.binding_key(session_id)
    lines = [f"{len(targets)} remote target(s):"]
    for target in targets:
        lines.append(
            render_target(
                target,
                current=target.key == bound,
                cwd=service.current_cwd(session_id, target) if target.key == bound else None,
            )
        )
    if bound is None:
        lines.append("This session is not bound; shell and file tool calls stay local.")
    return "\n".join(lines)


class RemoteTargetsTool(Tool):
    """Inventory management for remote targets."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="remote_targets",
                name="remote_targets",
                description=DESCRIPTION,
                input_params={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["list", "bind", "forget"],
                            "description": "list recorded targets, bind this session to one, or forget one.",
                        },
                        "reference": {
                            "type": "string",
                            "description": "Target to bind or forget, as user@host[:port].",
                        },
                    },
                    "required": ["action"],
                },
            )
        )

    async def invoke(self, inputs: dict[str, Any], **kwargs: Any) -> ToolOutput:
        """Dispatch to the requested inventory action."""
        try:
            return self._invoke(inputs, kwargs)
        except RemoteOpsError as exc:
            return ToolOutput(success=False, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - never leak a traceback
            logger.exception("remote_targets failed")
            return ToolOutput(success=False, error=f"remote_targets failed: {exc}")

    def _invoke(self, inputs: dict[str, Any], kwargs: dict[str, Any]) -> ToolOutput:
        """Implement the actions."""
        payload = _payload(inputs)
        action = str(payload.get("action") or "list").strip().lower()
        if action not in ACTIONS:
            return ToolOutput(success=False, error=f"unknown action: {action}")
        service = get_service()
        session_id = _session_id(kwargs)

        if action == "list":
            text = render_list(service, session_id)
            return ToolOutput(success=True, data={"content": text, **service.inventory.snapshot()})

        raw = payload.get("reference")
        if not isinstance(raw, str) or not raw.strip():
            return ToolOutput(success=False, error=f"{action} requires a reference such as user@host")

        try:
            ref = parse_reference(raw)
        except InvalidReference as exc:
            return ToolOutput(success=False, error=str(exc))

        if action == "bind":
            if session_id is None:
                return ToolOutput(success=False, error="cannot bind: the session has no id")
            try:
                target = service.inventory.bind(session_id, ref.endpoint)
            except InvalidReference as exc:
                return ToolOutput(
                    success=False,
                    error=f"{exc}; connect to it with remote_connect first",
                )
            service.require_binding(session_id)
            text = f"Bound this session to {target.key} (root={target.remote_root})."
            return ToolOutput(success=True, data={"content": text, "target": target.to_dict()})

        if action == "forget":
            known = service.inventory.get(ref.endpoint)
            removed = service.inventory.remove(ref.endpoint)
            get_vault().forget(ref.endpoint, known.credential_ref if known else None)
            if not removed:
                return ToolOutput(success=False, error=f"unknown remote target: {ref.endpoint}")
            text = f"Forgot {ref.endpoint} and its stored credential."
            return ToolOutput(success=True, data={"content": text, "target": ref.endpoint})

        return ToolOutput(success=False, error=f"unknown action: {action}")

    async def stream(self, inputs: dict[str, Any], **kwargs: Any):
        """Single-shot tool: stream yields the same result once."""
        yield await self.invoke(inputs, **kwargs)
