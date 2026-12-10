# coding: utf-8
"""Handler behaviour: receipts, actions and rendering."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from jiuwenswarm.extensions_v2.webui.constants import CODE_DELIVERY_FAILED, WebUIEvent
from jiuwenswarm.extensions_v2.webui.models import (
    RenderStatus,
    RenderTarget,
    UiActionInput,
    UiActionOutput,
    UiRenderOutput,
)

from remote_ops_ui.extension import INSTANCE_KEY, SLOT_ID, RemoteOpsUIExtension, create_extension

PACKAGE_ID = "remote-ops.ui"
CONNECTION = "conn-1"
SESSION = "session-1"


class FakeRegistrar:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def register_event_handler(self, event_name, handler, pattern, level):
        self.calls.append((event_name, handler, pattern, level))


class FakeOps:
    """Records renders and answers with a fixed status."""

    def __init__(self, status: RenderStatus = RenderStatus.DELIVERED, session_id: str | None = SESSION) -> None:
        self.renders: list = []
        self._status = status
        self.package_metadata = SimpleNamespace(package_id=PACKAGE_ID)
        self.session_context = SimpleNamespace(session_id=session_id) if session_id else None
        self.ui = SimpleNamespace(render=self._render)

    async def _render(self, request):
        self.renders.append(request)
        return UiRenderOutput(status=self._status, revision=len(self.renders))


def target():
    return RenderTarget(
        session_id="",
        slot_id=SLOT_ID,
        package_id=PACKAGE_ID,
        instance_key=INSTANCE_KEY,
        scope="application",
        connection_id=CONNECTION,
    )


def event(event_type: str, payload: dict | None = None):
    return SimpleNamespace(
        event_input=UiActionInput(event_type=event_type, target=target(), payload=payload or {})
    )


def accepted_next(value: UiActionOutput | None = None):
    async def call(_event):
        return value or UiActionOutput(accepted=True, status="ok")

    return call


def document(path):
    payload = {
        "schema_version": 1,
        "targets": {
            "deploy@10.0.0.5:22": {
                "user": "deploy",
                "host": "10.0.0.5",
                "remote_root": "/srv/app",
                "name": "prod-api",
                "status": "bound",
                "via": "connect",
                "last_seen": 20.0,
            },
            "ops@10.0.0.9:22": {
                "user": "ops",
                "host": "10.0.0.9",
                "remote_root": ".",
                "name": "staging",
                "status": "observed",
                "via": "command",
                "last_seen": 10.0,
            },
        },
        "bindings": {},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture()
def extension(state_dir, monkeypatch):
    """An extension bound to an isolated inventory document."""
    document(state_dir / "remote_targets.json")
    monkeypatch.setenv("JIUWENSWARM_REMOTE_OPS_DIR", str(state_dir))
    return RemoteOpsUIExtension()


def test_factory_returns_the_extension():
    assert create_extension().__class__ is RemoteOpsUIExtension


def test_registration_targets_the_settings_slot(extension):
    registrar = FakeRegistrar()

    extension.register(registrar)

    names = [call[0] for call in registrar.calls]
    assert names == [WebUIEvent.READY.value, WebUIEvent.CLICK.value]
    assert all(call[2] == {"target.slot_id": SLOT_ID} for call in registrar.calls)


def test_render_is_deferred_until_first_use(state_dir, monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_REMOTE_OPS_DIR", str(state_dir))
    created = RemoteOpsUIExtension()

    assert created._store is None
    assert created.store.path.parent == state_dir


def test_ready_renders_the_list(extension):
    ops = FakeOps()

    receipt = asyncio.run(extension.on_ready(event("ui.ready"), ops, accepted_next()))

    assert receipt.accepted is True
    assert receipt.status == "rendered"
    assert len(ops.renders) == 1
    render = ops.renders[0]
    assert render.target.slot_id == SLOT_ID
    assert render.target.package_id == PACKAGE_ID
    assert render.root.component == "Panel"


def test_a_rejected_chain_never_renders(extension):
    ops = FakeOps()
    rejected = UiActionOutput(accepted=False, status="denied")

    receipt = asyncio.run(extension.on_ready(event("ui.ready"), ops, accepted_next(rejected)))

    assert receipt is rejected
    assert ops.renders == []


def test_context_without_package_metadata_is_refused(extension):
    ops = SimpleNamespace(package_metadata=None, session_context=None, ui=SimpleNamespace(render=None))

    receipt = asyncio.run(extension.on_ready(event("ui.ready"), ops, accepted_next()))

    assert receipt.accepted is False
    assert receipt.status == "context_unavailable"


def test_delivery_failure_is_reported(extension):
    ops = FakeOps(status=RenderStatus.DELIVERY_FAILED)

    receipt = asyncio.run(extension.on_ready(event("ui.ready"), ops, accepted_next()))

    assert receipt.accepted is False
    assert receipt.status == "render_failed"
    assert receipt.code == CODE_DELIVERY_FAILED


def test_bind_action_writes_the_binding(extension, state_dir):
    ops = FakeOps()

    receipt = asyncio.run(
        extension.on_click(
            event("ui.click", {"action_id": "bind", "args": {"key": "ops@10.0.0.9:22"}}),
            ops,
            accepted_next(),
        )
    )

    assert receipt.accepted is True
    assert receipt.status == "bound"
    assert extension.store.binding(SESSION) == "ops@10.0.0.9:22"


def test_bind_without_a_session_is_reported(extension):
    ops = FakeOps(session_id=None)

    receipt = asyncio.run(
        extension.on_click(
            event("ui.click", {"action_id": "bind", "args": {"key": "ops@10.0.0.9:22"}}),
            ops,
            accepted_next(),
        )
    )

    assert receipt.accepted is True
    assert receipt.status == "bind_without_session"
    assert extension.store.binding(SESSION) is None


def test_bind_of_an_unknown_target_is_reported(extension):
    receipt = asyncio.run(
        extension.on_click(
            event("ui.click", {"action_id": "bind", "args": {"key": "ghost@10.9.9.9:22"}}),
            FakeOps(),
            accepted_next(),
        )
    )

    assert receipt.status == "unknown_target"


def test_forget_action_removes_the_target(extension):
    receipt = asyncio.run(
        extension.on_click(
            event("ui.click", {"action_id": "forget", "args": {"key": "ops@10.0.0.9:22"}}),
            FakeOps(),
            accepted_next(),
        )
    )

    assert receipt.status == "forgotten"
    assert [row["key"] for row in extension.store.targets()] == ["deploy@10.0.0.5:22"]


def test_refresh_needs_no_arguments(extension):
    receipt = asyncio.run(extension.on_click(event("ui.click", {"action_id": "refresh"}), FakeOps(), accepted_next()))
    assert receipt.status == "refreshed"


def test_an_action_without_a_key_is_reported(extension):
    receipt = asyncio.run(extension.on_click(event("ui.click", {"action_id": "bind"}), FakeOps(), accepted_next()))
    assert receipt.status == "action_without_key"


def test_an_unknown_action_is_refused(extension):
    ops = FakeOps()

    receipt = asyncio.run(extension.on_click(event("ui.click", {"action_id": "drop"}), ops, accepted_next()))

    assert receipt.accepted is False
    assert receipt.status == "unknown_action"
    assert ops.renders == []


def test_the_wrong_input_type_is_rejected(extension):
    broken = SimpleNamespace(event_input={"not": "a request"})

    with pytest.raises(TypeError):
        asyncio.run(extension.on_ready(broken, FakeOps(), accepted_next()))
