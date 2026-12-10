# coding: utf-8
"""The ``remote_targets`` inventory tool."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from support import SESSION_ID, bind_session

from remote_ops.core.credentials import CredentialVault, set_vault
from remote_ops.core.target import RemoteTarget
from remote_ops.tools.remote_targets import RemoteTargetsTool


def call(tool: RemoteTargetsTool, **args):
    return asyncio.run(tool.invoke(args, session=SimpleNamespace(get_session_id=lambda: SESSION_ID)))


@pytest.fixture()
def bound(state_dir):
    rail, factory, service = bind_session(state_dir)
    set_vault(CredentialVault(disabled=True))
    try:
        yield service
    finally:
        set_vault(None)


def test_list_marks_the_current_binding(bound):
    result = call(RemoteTargetsTool(), action="list")

    assert result.success is True
    content = result.data["content"]
    assert "deploy@10.0.0.5:22" in content
    assert "* deploy" in content
    assert "1 remote target(s)" in content


def test_list_on_an_empty_inventory(state_dir, inventory):
    set_vault(CredentialVault(disabled=True))
    result = call(RemoteTargetsTool(), action="list")
    assert "No remote targets" in result.data["content"]


def test_list_comes_first_by_default(bound):
    result = call(RemoteTargetsTool())
    assert result.success is True
    assert "remote target(s)" in result.data["content"]


def test_bind_switches_the_session(bound):
    bound.inventory.register(RemoteTarget(user="ops", host="10.0.0.9", name="staging"))

    result = call(RemoteTargetsTool(), action="bind", reference="ops@10.0.0.9")

    assert result.success is True
    assert bound.inventory.binding_key(SESSION_ID) == "ops@10.0.0.9:22"
    assert bound.inventory.get("ops@10.0.0.9:22").status == "bound"


def test_bind_rejects_an_unknown_target(bound):
    result = call(RemoteTargetsTool(), action="bind", reference="ghost@10.1.1.1")

    assert result.success is False
    assert "remote_connect" in result.error


def test_bind_requires_a_reference(bound):
    result = call(RemoteTargetsTool(), action="bind")
    assert result.success is False
    assert "reference" in result.error


def test_bind_rejects_a_malformed_reference(bound):
    result = call(RemoteTargetsTool(), action="bind", reference="host:notaport")
    assert result.success is False


def test_forget_removes_target_and_binding(bound):
    result = call(RemoteTargetsTool(), action="forget", reference="deploy@10.0.0.5:22")

    assert result.success is True
    assert bound.inventory.get("deploy@10.0.0.5:22") is None
    assert bound.inventory.binding(SESSION_ID) is None


def test_forget_unknown_target_fails(bound):
    result = call(RemoteTargetsTool(), action="forget", reference="ghost@10.2.2.2")
    assert result.success is False
    assert "unknown remote target" in result.error


def test_unknown_action_is_rejected(bound):
    result = call(RemoteTargetsTool(), action="destroy")
    assert result.success is False
    assert "unknown action" in result.error


def test_stream_yields_one_result(bound):
    tool = RemoteTargetsTool()

    async def drain():
        return [item async for item in tool.stream({"action": "list"})]

    assert len(asyncio.run(drain())) == 1


def test_card_shape(bound):
    card = RemoteTargetsTool().card
    assert card.id == "remote_targets"
    assert card.name == "remote_targets"
    assert card.input_params["required"] == ["action"]
    assert card.input_params["properties"]["action"]["enum"] == ["list", "bind", "forget"]
