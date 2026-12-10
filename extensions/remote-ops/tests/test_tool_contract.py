# coding: utf-8
"""Both tools return ``ToolOutput``, which is what the ability layer renders.

The bundled validator's hot-load worker insists on a ``dict`` return value. The
runtime is wider: ``Tool.render_for_llm`` renders a ``ToolOutput`` through
``data["content"]`` on success and ``error`` on failure, and every built-in
filesystem tool (``openjiuwen/harness/tools/filesystem.py``) returns
``ToolOutput``. These tests pin the contract to the code the agent actually
executes, so the choice is verified rather than assumed.
"""

from __future__ import annotations

import asyncio

import pytest

from openjiuwen.core.foundation.tool import ToolOutput

from remote_ops.tools.remote_connect import RemoteConnectTool
from remote_ops.tools.remote_targets import RemoteTargetsTool


@pytest.mark.parametrize("factory", [RemoteConnectTool, RemoteTargetsTool])
def test_tool_cards_are_registrable(factory):
    card = factory().card

    assert card.id == card.name
    assert card.input_params["type"] == "object"


@pytest.mark.parametrize(
    ("factory", "payload", "expected"),
    [
        (RemoteConnectTool, {}, "reference"),
        (RemoteTargetsTool, {"action": "bogus"}, "action"),
        (RemoteTargetsTool, {"action": "bind"}, "reference"),
    ],
)
def test_bad_input_fails_closed_and_renders_the_error(factory, payload, expected, state_dir):
    """The invocation path the validator exercises: an unusable payload."""
    tool = factory()
    output = asyncio.run(tool.invoke(payload))

    assert isinstance(output, ToolOutput)
    assert output.success is False
    assert expected in output.error
    assert expected in tool.render_for_llm(output)


def test_default_action_lists_without_arguments(state_dir):
    """``remote_targets`` defaults to ``list`` so a bare call is still useful."""
    tool = RemoteTargetsTool()
    output = asyncio.run(tool.invoke({}))

    assert isinstance(output, ToolOutput)
    assert output.success is True
    assert "remote_connect" in tool.render_for_llm(output)


def test_render_for_llm_uses_data_content_on_success():
    """The render rule the rail relies on when it substitutes a result."""
    tool = RemoteTargetsTool()
    output = ToolOutput(success=True, data={"content": "2 targets"})

    assert tool.render_for_llm(output) == "2 targets"
