# coding: utf-8
"""Settings contribution for the remote target inventory.

This package is the UI half of ``remote_ops``. It owns no transport and no
session: it reads the inventory document, renders it into the Settings page and
applies the two user actions (bind, forget). Everything that talks to a host stays
in ``remote_ops``.
"""

from __future__ import annotations

import logging
from typing import Any

from openjiuwen.core.events import Event, EventHandlerOps, EventNext, HandlerLevel
from openjiuwen.core.extension import ExtensionRegistrar
from jiuwenswarm.extensions_v2.webui.constants import CODE_DELIVERY_FAILED, WebUIEvent
from jiuwenswarm.extensions_v2.webui.models import (
    RenderStatus,
    RenderTarget,
    UiActionInput,
    UiActionOutput,
    UiRenderInput,
    UiRenderOutput,
)

from .store import TargetStore
from .tree import (
    ACTION_BIND,
    ACTION_FORGET,
    ACTION_REFRESH,
    build_tree,
)

logger = logging.getLogger(__name__)

#: Slot this package contributes to.
SLOT_ID = "application.settings"

#: Instance key declared in the manifest.
INSTANCE_KEY = "remote-targets"

#: Actions the buttons may request.
ACTIONS = frozenset({ACTION_BIND, ACTION_FORGET, ACTION_REFRESH})


class RemoteOpsUIExtension:
    """Registers the Settings handlers for the ``application.settings`` slot."""

    def __init__(self, store: TargetStore | None = None) -> None:
        self._store = store

    @property
    def store(self) -> TargetStore:
        """Return the store, creating it lazily so registration writes nothing."""
        if self._store is None:
            self._store = TargetStore()
        return self._store

    def register(self, registrar: ExtensionRegistrar) -> None:
        """Subscribe to the slot's lifecycle and click events."""
        registrar.register_event_handler(
            WebUIEvent.READY.value,
            self.on_ready,
            {"target.slot_id": SLOT_ID},
            HandlerLevel.USER,
        )
        registrar.register_event_handler(
            WebUIEvent.CLICK.value,
            self.on_click,
            {"target.slot_id": SLOT_ID},
            HandlerLevel.USER,
        )

    async def on_ready(
        self,
        event: Event,
        ops: EventHandlerOps | None,
        next_handler: EventNext,
    ) -> UiActionOutput:
        """Render the target list when the item mounts."""
        request = event.event_input
        if not isinstance(request, UiActionInput):
            raise TypeError("ui.ready requires UiActionInput")
        return await self._run(event, request, ops, next_handler, action=None)

    async def on_click(
        self,
        event: Event,
        ops: EventHandlerOps | None,
        next_handler: EventNext,
    ) -> UiActionOutput:
        """Apply one button action, then re-render the list."""
        request = event.event_input
        if not isinstance(request, UiActionInput):
            raise TypeError("ui.click requires UiActionInput")
        action = str((request.payload or {}).get("action_id") or "")
        if action not in ACTIONS:
            return UiActionOutput(False, "unknown_action")
        payload = dict(request.payload or {})
        return await self._run(event, request, ops, next_handler, action=action, payload=payload)

    async def _run(
        self,
        event: Event,
        request: UiActionInput,
        ops: EventHandlerOps | None,
        next_handler: EventNext,
        *,
        action: str | None,
        payload: dict[str, Any] | None = None,
    ) -> UiActionOutput:
        """Continue the chain, apply the action, then render."""
        receipt = await next_handler(event)
        if not isinstance(receipt, UiActionOutput):
            raise TypeError("ui events must return UiActionOutput")
        if not receipt.accepted:
            return receipt
        if ops is None or ops.package_metadata is None:
            return UiActionOutput(accepted=False, status="context_unavailable")

        # Application slots carry no chat id, so the binding fact comes from the session
        # context the host attaches to every handler invocation.
        session_id = request.target.session_id
        if not session_id and ops.session_context is not None:
            session_id = getattr(ops.session_context, "session_id", "") or ""

        status = self._apply(action, payload or {}, session_id)
        try:
            tree = self._build(session_id)
        except Exception as exc:  # noqa: BLE001 - a panel must never break Settings
            logger.warning("remote_ops_ui: cannot build the target tree: %s", exc)
            return UiActionOutput(accepted=False, status="store_unavailable")

        target = RenderTarget(
            session_id=request.target.session_id,
            slot_id=SLOT_ID,
            package_id=ops.package_metadata.package_id,
            instance_key=request.target.instance_key or INSTANCE_KEY,
            scope=request.target.scope or "application",
            connection_id=request.target.connection_id,
        )
        output = await ops.ui.render(UiRenderInput(target=target, root=tree))
        if not isinstance(output, UiRenderOutput) or output.status is not RenderStatus.DELIVERED:
            return UiActionOutput(accepted=False, status="render_failed", code=CODE_DELIVERY_FAILED)
        return UiActionOutput(accepted=True, status=status)

    def _apply(self, action: str | None, payload: dict[str, Any], session_id: str) -> str:
        """Apply one action and return the status word for the receipt."""
        if action is None:
            return "rendered"
        args = payload.get("args")
        key = args.get("key") if isinstance(args, dict) else None
        if action == ACTION_REFRESH:
            return "refreshed"
        if not isinstance(key, str) or not key.strip():
            return "action_without_key"
        if action == ACTION_BIND:
            if not session_id:
                return "bind_without_session"
            return "bound" if self.store.bind(session_id, key) else "unknown_target"
        if action == ACTION_FORGET:
            return "forgotten" if self.store.forget(key) else "unknown_target"
        return "unknown_action"

    def _build(self, session_id: str):
        """Build the render tree from the current inventory."""
        return build_tree(
            self.store.targets(),
            bound_key=self.store.binding(session_id or None),
        )


def create_extension() -> RemoteOpsUIExtension:
    """Entry point required by the system plugin loader."""
    return RemoteOpsUIExtension()
