# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""JiuwenSwarm shim for ``claude_agent_sdk``, backed by CodeAgent's ACP mode.

CodeAgent CLI is a Claude-Code-compatible agent, but it exposes ACP instead of
the SDK's stream-json transport, and its build refuses the SDK version gate.
This package provides the imports JiuwenSwarm's Claude harness needs and runs
the turns over ``codeagent --acp``.

Install and remove it with ``scripts/codeagent_claude_sdk_shim.py``; it is only
installed when a real ``claude-agent-sdk`` is absent, and uninstall proves
ownership through the ``_shim`` marker before deleting anything.
"""

from __future__ import annotations

import json
from typing import Any

from ._internal.transport.subprocess_cli import SubprocessCLITransport
from ._shim import SHIM_ID, SHIM_VERSION
from ._types import (
    AssistantMessage,
    CLIConnectionError,
    CLINotFoundError,
    ClaudeAgentOptions,
    ClaudeSDKError,
    HookMatcher,
    Message,
    PermissionResultAllow,
    PermissionResultDeny,
    ProcessError,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    parse_frame,
)

__all__ = [
    "AssistantMessage",
    "CLIConnectionError",
    "CLINotFoundError",
    "ClaudeAgentOptions",
    "ClaudeSDKClient",
    "ClaudeSDKError",
    "HookMatcher",
    "Message",
    "PermissionResultAllow",
    "PermissionResultDeny",
    "ProcessError",
    "ResultMessage",
    "SHIM_ID",
    "SHIM_VERSION",
    "StreamEvent",
    "SubprocessCLITransport",
    "SystemMessage",
    "TextBlock",
    "ThinkingBlock",
    "ToolResultBlock",
    "ToolUseBlock",
    "UserMessage",
    "create_sdk_mcp_server",
    "delete_session",
    "tool",
]


class ClaudeSDKClient:
    """SDK client surface: one ACP session, turns driven by ``query``."""

    def __init__(self, options: ClaudeAgentOptions | None = None, transport: Any = None) -> None:
        self.options = options or ClaudeAgentOptions()
        self._transport = transport
        self._model = getattr(self.options, "model", None)

    async def connect(self) -> None:
        if self._transport is None:
            self._transport = SubprocessCLITransport(options=self.options)
        await self._transport.connect()

    async def query(self, prompt: Any, *_args: Any, **_kwargs: Any) -> None:
        if self._transport is None:
            raise CLIConnectionError("connect() first")
        frames: list[dict[str, Any]] = []
        if isinstance(prompt, str):
            frames.append({"type": "user", "message": {"role": "user", "content": prompt}, "uuid": ""})
        else:
            async for item in prompt:
                if isinstance(item, dict):
                    frames.append(item)
        for frame in frames:
            await self._transport.write(json.dumps(frame, ensure_ascii=False))

    async def receive_messages(self):  # noqa: ANN201 - async generator
        if self._transport is None:
            raise CLIConnectionError("connect() first")
        async for frame in self._transport.read_messages():
            message = parse_frame(frame)
            if message is not None:
                yield message

    async def receive_response(self):  # noqa: ANN201 - async generator
        async for message in self.receive_messages():
            yield message
            if isinstance(message, ResultMessage):
                return

    async def interrupt(self) -> None:
        transport = self._inner_transport()
        if transport is not None:
            await transport.interrupt()

    async def set_model(self, model: str) -> None:
        self._model = model

    async def set_permission_mode(self, _mode: str) -> None:
        """ACP has no mid-session permission switch; keep the current mode."""
        return None

    async def get_server_info(self) -> dict[str, Any]:
        transport = self._inner_transport()
        return transport.server_info() if transport is not None else {}

    async def disconnect(self) -> None:
        if self._transport is not None:
            await self._transport.close()
            self._transport = None

    async def __aenter__(self) -> ClaudeSDKClient:
        await self.connect()
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.disconnect()

    def _inner_transport(self) -> Any:
        """Unwrap the harness's lifecycle tap to reach the ACP transport."""
        if self._transport is None:
            return None
        return getattr(self._transport, "inner", self._transport)


def create_sdk_mcp_server(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """Placeholder: this shim does not host in-process MCP servers."""
    return {}


def tool(*_args: Any, **_kwargs: Any):  # noqa: ANN201 - decorator passthrough
    """Placeholder decorator kept for import compatibility."""

    def _wrap(func: Any) -> Any:
        return func

    return _wrap


def delete_session(_session_id: str, directory: str | None = None) -> bool:
    """ACP sessions are not persisted on disk; nothing to delete."""
    return False
