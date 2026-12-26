# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Shared types and helpers of the CodeAgent-backed Claude SDK shim."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_AGENT_NAME = "codeagent"


class ClaudeSDKError(Exception):
    """Base error of the SDK surface."""


class CLINotFoundError(ClaudeSDKError):
    """The agent executable could not be found."""


class CLIConnectionError(ClaudeSDKError):
    """The agent process could not be reached or spoke garbage."""


class ProcessError(ClaudeSDKError):
    """The agent process failed."""

    def __init__(self, message: str, *, exit_code: int | None = None, stderr: str | None = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.stderr = stderr


@dataclass
class TextBlock:
    text: str


@dataclass
class ThinkingBlock:
    thinking: str
    signature: str = ""


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResultBlock:
    tool_use_id: str
    content: Any = None
    is_error: bool | None = None


@dataclass
class Message:
    content: Any = None


@dataclass
class AssistantMessage(Message):
    model: str | None = None
    parent_tool_use_id: str | None = None
    error: Any = None


@dataclass
class UserMessage(Message):
    parent_tool_use_id: str | None = None


@dataclass
class SystemMessage(Message):
    subtype: str = "system"
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResultMessage(Message):
    subtype: str = "success"
    duration_ms: int = 0
    duration_api_ms: int = 0
    is_error: bool = False
    num_turns: int = 1
    session_id: str = ""
    total_cost_usd: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)
    result: str | None = None


@dataclass
class StreamEvent(Message):
    event: dict[str, Any] = field(default_factory=dict)


@dataclass
class PermissionResultAllow:
    updated_input: dict[str, Any] | None = None
    updated_permissions: Any = None


@dataclass
class PermissionResultDeny:
    message: str = ""
    interrupt: bool = False


@dataclass
class HookMatcher:
    matcher: str | None = None
    hooks: Any = None


@dataclass(init=False)
class ClaudeAgentOptions:
    """Permissive stand-in for the SDK options object.

    The harness builds this with many keyword arguments that only the real SDK
    understands; unknown fields are stored and ignored.
    """

    cli_path: str | None = None
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    system_prompt: str | None = None
    permission_mode: str | None = None
    model: str | None = None
    mcp_servers: Any = field(default_factory=dict)
    can_use_tool: Any = None
    max_turns: int | None = None
    add_dirs: tuple[str, ...] = ()
    resume: str | None = None
    session_id: str | None = None
    include_partial_messages: bool = False
    settings: str | None = None
    extra_args: dict[str, Any] = field(default_factory=dict)

    def __init__(self, **kwargs: Any) -> None:
        for name, value in kwargs.items():
            setattr(self, name, value)

    def __getattr__(self, name: str) -> Any:
        # Unknown SDK knobs read as None instead of raising mid-turn.
        if name.startswith("__"):
            raise AttributeError(name)
        return None


def _windows_command(name: str) -> str | None:
    for suffix in (".bat", ".cmd", ".exe"):
        found = shutil.which(name + suffix)
        if found:
            return found
    return shutil.which(name)


def _default_install_path() -> str | None:
    if sys.platform == "win32":
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if root:
                candidate = Path(root) / "CodeAgentCLI" / "codeagent.bat"
                if candidate.is_file():
                    return str(candidate)
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidate = Path(local) / "Programs" / "CodeAgentCLI" / "codeagent.bat"
            if candidate.is_file():
                return str(candidate)
        return None
    return shutil.which("codeagent")


def resolve_codeagent_command(cli_path: str | None = None) -> str:
    """Return the CodeAgent executable to spawn, or raise ``CLINotFoundError``."""
    if cli_path and Path(cli_path).exists():
        return cli_path
    found = _windows_command(_AGENT_NAME) if sys.platform == "win32" else shutil.which(_AGENT_NAME)
    if not found:
        found = _default_install_path()
    if not found:
        raise CLINotFoundError(
            "CodeAgent CLI not found: install it or set cli_path (the shim searches "
            "PATH and %ProgramFiles%\\CodeAgentCLI)"
        )
    return found


def spawn_argv(command: str) -> list[str]:
    """Build argv, routing Windows batch shims through the command interpreter."""
    if sys.platform == "win32" and Path(command).suffix.lower() in (".bat", ".cmd"):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", command, "--acp"]
    return [command, "--acp"]


def acp_mcp_servers(servers: Any) -> list[dict[str, Any]]:
    """Translate the SDK's MCP mapping into ACP's ``mcpServers`` array."""
    if isinstance(servers, list):
        return [item for item in servers if isinstance(item, dict)]
    if not isinstance(servers, dict):
        return []
    result: list[dict[str, Any]] = []
    for name, spec in servers.items():
        if not isinstance(spec, dict):
            continue
        kind = str(spec.get("type") or "stdio")
        entry: dict[str, Any] = {"name": str(name), "type": kind}
        if kind == "stdio":
            entry["command"] = spec.get("command")
            entry["args"] = list(spec.get("args") or [])
            env = spec.get("env")
            if isinstance(env, dict):
                entry["env"] = [{"name": k, "value": str(v)} for k, v in env.items()]
        else:
            entry["url"] = spec.get("url")
            headers = spec.get("headers")
            if isinstance(headers, dict):
                entry["headers"] = [{"name": k, "value": str(v)} for k, v in headers.items()]
        result.append(entry)
    return result


def user_frame_text(item: Any) -> str:
    """Extract the text of a stream-json user frame written by the harness."""
    if not isinstance(item, dict):
        return ""
    message = item.get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text") or "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


def content_blocks(content: Any) -> list[Any]:
    """Translate stream-json content into SDK content blocks."""
    if isinstance(content, str):
        return [TextBlock(text=content)]
    blocks: list[Any] = []
    if not isinstance(content, list):
        return blocks
    for block in content:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if block_type == "text":
            blocks.append(TextBlock(text=str(block.get("text") or "")))
        elif block_type == "thinking":
            blocks.append(ThinkingBlock(thinking=str(block.get("thinking") or "")))
        elif block_type == "tool_use":
            blocks.append(ToolUseBlock(
                id=str(block.get("id") or ""),
                name=str(block.get("name") or ""),
                input=block.get("input") if isinstance(block.get("input"), dict) else {},
            ))
        elif block_type == "tool_result":
            blocks.append(ToolResultBlock(
                tool_use_id=str(block.get("tool_use_id") or ""),
                content=block.get("content"),
                is_error=block.get("is_error"),
            ))
    return blocks


def parse_frame(frame: dict[str, Any]) -> Any:
    """Turn one stream-json frame into the SDK message the harness expects."""
    kind = frame.get("type")
    if kind == "system":
        return SystemMessage(subtype=str(frame.get("subtype") or "system"), data=frame)
    if kind == "assistant":
        message = frame.get("message") or {}
        return AssistantMessage(
            content=content_blocks(message.get("content")),
            model=message.get("model"),
        )
    if kind == "user":
        message = frame.get("message") or {}
        return UserMessage(content=content_blocks(message.get("content")))
    if kind == "result":
        return ResultMessage(
            subtype=str(frame.get("subtype") or "success"),
            duration_ms=int(frame.get("duration_ms") or 0),
            duration_api_ms=int(frame.get("duration_api_ms") or 0),
            is_error=bool(frame.get("is_error")),
            num_turns=int(frame.get("num_turns") or 1),
            session_id=str(frame.get("session_id") or ""),
            total_cost_usd=float(frame.get("total_cost_usd") or 0.0),
            usage=frame.get("usage") if isinstance(frame.get("usage"), dict) else {},
            result=frame.get("result"),
        )
    if kind == "stream_event":
        return StreamEvent(event=frame.get("event") or {})
    return None
