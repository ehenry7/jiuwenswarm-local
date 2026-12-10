# coding: utf-8
"""``remote_connect`` tool behaviour."""

from __future__ import annotations

import asyncio

from fakes import FakeFactory

from remote_ops.core.errors import ConnectionFailed
from remote_ops.core.inventory import Inventory
from remote_ops.core.service import RemoteOpsService, get_service, set_service
from remote_ops.tools.remote_connect import RemoteConnectTool


class FakeSession:
    """Minimal stand-in for a harness session."""

    def __init__(self, session_id: str) -> None:
        self._session_id = session_id

    def get_session_id(self) -> str:
        return self._session_id


def install_service(state_dir, **factory_kwargs) -> FakeFactory:
    """Create a service backed by a fake transport factory and install it."""
    factory = FakeFactory(**factory_kwargs)
    service = RemoteOpsService(inventory=Inventory().load(), transport_factory=factory)
    set_service(service)
    return factory


def invoke(payload, session_id="session-1"):
    tool = RemoteConnectTool()
    return asyncio.run(tool.invoke(payload, session=FakeSession(session_id)))


def test_tool_card_is_registrable():
    card = RemoteConnectTool().card
    assert card.id == "remote_connect"
    assert card.name == "remote_connect"
    assert card.input_params["type"] == "object"
    assert card.input_params["required"] == ["reference"]


def test_connect_registers_and_binds(state_dir):
    install_service(state_dir)

    result = invoke({"reference": "deploy@10.0.0.5", "remote_root": "/srv/app"})

    assert result.success is True
    assert result.data["auto_registered"] is True
    assert result.data["target"]["mode"] == "remote_only"
    assert "Connected to deploy@10.0.0.5:22" in result.data["content"]

    inventory = Inventory().load()
    assert inventory.get("deploy@10.0.0.5:22") is not None
    assert inventory.binding("session-1") is not None


def test_connect_returns_capabilities(state_dir):
    install_service(state_dir)

    result = invoke({"reference": "deploy@host"})

    assert result.data["capabilities"]["has_rg"] is True
    assert "ripgrep available" in result.data["content"]


def test_connect_warns_when_root_is_missing(state_dir):
    install_service(state_dir, handler=lambda command, cwd: _fail_root(command, cwd))

    result = invoke({"reference": "deploy@host", "remote_root": "/missing"})

    assert result.success is True
    assert result.data["root_exists"] is False
    assert "does not exist" in result.data["content"]


def test_invalid_reference_is_rejected(state_dir):
    install_service(state_dir)

    result = invoke({"reference": "deploy@host:not-a-port"})

    assert result.success is False
    assert "invalid connection request" in result.error


def test_connection_failure_is_reported(state_dir):
    install_service(state_dir, fail=ConnectionFailed("auth failed"))

    result = invoke({"reference": "deploy@host"})

    assert result.success is False
    assert "auth failed" in result.error


def test_trust_host_key_is_recorded(state_dir):
    install_service(state_dir)

    result = invoke({"reference": "deploy@host", "trust_host_key": True})

    assert result.data["target"]["host_key_policy"] == "trust"


def test_key_path_is_expanded(state_dir, monkeypatch):
    install_service(state_dir)
    monkeypatch.setenv("HOME", "/home/tester")
    monkeypatch.setenv("USERPROFILE", "/home/tester")

    result = invoke({"reference": "deploy@host", "key_path": "~/.ssh/id_ed25519"})

    key_path = result.data["target"]["key_path"]
    assert "~" not in key_path
    assert key_path.endswith(".ssh/id_ed25519")


def test_mode_mirror_is_accepted(state_dir):
    install_service(state_dir)

    result = invoke({"reference": "deploy@host", "mode": "mirror"})

    assert result.success is True
    assert result.data["target"]["mode"] == "mirror"


def test_second_session_binds_independently(state_dir):
    install_service(state_dir)

    invoke({"reference": "deploy@host-a"}, session_id="s1")
    invoke({"reference": "deploy@host-b"}, session_id="s2")

    inventory = Inventory().load()
    assert inventory.binding("s1").host == "host-a"
    assert inventory.binding("s2").host == "host-b"
    assert len(inventory.targets()) == 2


def test_tool_uses_the_process_service(state_dir):
    install_service(state_dir)

    assert get_service().inventory is not None
    invoke({"reference": "deploy@host"})
    assert get_service().binding("session-1") is not None


def _fail_root(command, cwd):
    from remote_ops.core.transport import ExecResult

    if command.startswith("test -d"):
        return ExecResult(exit_status=1, pwd=cwd)
    return ExecResult(exit_status=0, pwd=cwd)
