# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""ACP session engine: one ``codeagent --acp`` child process, JSON-RPC over stdio."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque
from typing import Any

from .types import (
    CLIConnectionError,
    ClaudeAgentOptions,
    PermissionResultAllow,
    ProcessError,
    acp_mcp_servers,
    resolve_codeagent_command,
    spawn_argv,
)

_DEFAULT_PROMPT_TIMEOUT_S = float(os.getenv("CODEAGENT_ACP_PROMPT_TIMEOUT_S", "900"))
_HANDSHAKE_TIMEOUT_S = float(os.getenv("CODEAGENT_ACP_HANDSHAKE_TIMEOUT_S", "90"))


class AcpSession:
    """Own the agent subprocess and translate its ACP updates into frames."""

    def __init__(self, options: ClaudeAgentOptions, *, handshake_timeout_s: float | None = None, prompt_timeout_s: float | None = None) -> None:
        self._options = options
        self._proc: Any = None
        self._handshake_timeout_s = float(handshake_timeout_s or _HANDSHAKE_TIMEOUT_S)
        self._prompt_timeout_s = float(prompt_timeout_s or _DEFAULT_PROMPT_TIMEOUT_S)
        self._reader: Any = None
        self._stderr_task: Any = None
        self._prompt_task: Any = None
        self._stderr: deque[str] = deque(maxlen=60)
        self._pending: dict[int, Any] = {}
        self._next_id = 0
        self._frames: asyncio.Queue | None = None
        self._closed = False
        self._ready = False
        self._session_id = ""
        self._models: list[dict[str, Any]] = []
        self._model = str(getattr(options, "model", None) or "")
        self._text_parts: list[str] = []

    @property
    def ready(self) -> bool:
        return self._ready

    async def start(self) -> None:
        command = resolve_codeagent_command(getattr(self._options, "cli_path", None))
        argv = spawn_argv(command)
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        extra = getattr(self._options, "env", None)
        if isinstance(extra, dict):
            env.update({str(k): str(v) for k, v in extra.items()})
        cwd = getattr(self._options, "cwd", None) or os.getcwd()
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                env=env,
            )
        except OSError as exc:
            raise CLIConnectionError(f"cannot start {command}: {exc}") from exc

        self._frames = asyncio.Queue()
        self._reader = asyncio.create_task(self._read_stdout(), name="codeagent-acp-reader")
        self._stderr_task = asyncio.create_task(self._read_stderr(), name="codeagent-acp-stderr")

        try:
            await self._request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "jiuwenswarm-claude-sdk-shim", "version": "0.1.0"},
                },
                timeout=self._handshake_timeout_s,
            )
            result = await self._request(
                "session/new",
                {
                    "cwd": os.path.abspath(cwd),
                    "mcpServers": acp_mcp_servers(getattr(self._options, "mcp_servers", None)),
                },
                timeout=self._handshake_timeout_s,
            )
        except Exception:
            await self.close()
            raise

        if not isinstance(result, dict) or not result.get("sessionId"):
            await self.close()
            raise CLIConnectionError(f"session/new returned {result!r}")
        self._session_id = str(result["sessionId"])
        models = result.get("models")
        available = models.get("availableModels") if isinstance(models, dict) else None
        self._models = [m for m in available if isinstance(m, dict)] if isinstance(available, list) else []
        if not self._model and isinstance(models, dict):
            self._model = str(models.get("currentModelId") or "")
        self._ready = True
        await self._frame({
            "type": "system",
            "subtype": "init",
            "session_id": self._session_id,
            "model": self._model,
        })

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._ready = False
        if self._frames is not None:
            await self._frames.put(None)
        if self._prompt_task is not None:
            self._prompt_task.cancel()
        for task in (self._reader, self._stderr_task):
            if task is not None:
                task.cancel()
                try:
                    await asyncio.gather(task, return_exceptions=True)
                except Exception:
                    pass
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                proc.stdin.close()
            except Exception:
                pass
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=8)
            except Exception:
                proc.kill()

    async def frames(self):  # noqa: ANN201 - async generator
        """Yield frames until the session closes."""
        frames = self._frames
        while frames is not None:
            frame = await frames.get()
            if frame is None:
                return
            yield frame

    async def submit(self, text: str) -> None:
        """Start one prompt turn; its result frame ends the turn."""
        if not self._ready:
            raise CLIConnectionError("ACP session is not connected")
        self._text_parts = []
        self._prompt_task = asyncio.create_task(self._run_prompt(text), name="codeagent-acp-prompt")

    async def interrupt(self) -> None:
        await self._notify("session/cancel", {"sessionId": self._session_id})

    def server_info(self) -> dict[str, Any]:
        models = [
            {
                "value": str(item.get("modelId") or ""),
                "displayName": str(item.get("name") or ""),
                "description": str(item.get("description") or ""),
                "supportedEffortLevels": [],
            }
            for item in self._models
            if item.get("modelId")
        ]
        return {"sessionId": self._session_id, "models": models, "model": self._model}

    @property
    def session_id(self) -> str:
        """Return the ACP session id the agent reported."""
        return self._session_id

    @classmethod
    def for_harness(
        cls,
        *,
        cli_path: str | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        mcp_servers: Any = None,
        model: str | None = None,
        permission_mode: str | None = None,
        system_prompt: str | None = None,
        handshake_timeout_s: float | None = None,
        prompt_timeout_s: float | None = None,
    ) -> "AcpSession":
        """Build a session from harness settings instead of an SDK options object.

        Args:
            cli_path: CodeAgent executable; empty means discover it.
            cwd: Working directory the agent runs in.
            env: Extra environment variables for the agent process.
            mcp_servers: Host MCP servers to forward to the session.
            model: Initial model id.
            permission_mode: Requested permission mode.
            system_prompt: Kept for parity; ACP sessions carry no prompt field.
            handshake_timeout_s: Initialize/session-new budget.
            prompt_timeout_s: Per-turn budget.

        Returns:
            An unstarted session.
        """
        options = ClaudeAgentOptions(
            cli_path=cli_path or None,
            cwd=cwd,
            env=dict(env or {}),
            mcp_servers=mcp_servers,
            model=model,
            permission_mode=permission_mode,
            system_prompt=system_prompt,
        )
        return cls(options, handshake_timeout_s=handshake_timeout_s, prompt_timeout_s=prompt_timeout_s)

    # -- internals ---------------------------------------------------------
    async def _frame(self, frame: dict[str, Any]) -> None:
        if self._frames is not None:
            await self._frames.put(frame)

    async def _run_prompt(self, text: str) -> None:
        started = time.monotonic()
        try:
            result = await self._request(
                "session/prompt",
                {"sessionId": self._session_id, "prompt": [{"type": "text", "text": text}]},
                timeout=self._prompt_timeout_s,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._frame({
                "type": "result",
                "subtype": "error",
                "is_error": True,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "duration_api_ms": 0,
                "num_turns": 1,
                "session_id": self._session_id,
                "total_cost_usd": 0.0,
                "usage": {},
                "result": str(exc),
            })
            return

        payload = result if isinstance(result, dict) else {}
        stop = str(payload.get("stopReason") or "end_turn")
        usage = payload.get("usage")
        await self._frame({
            "type": "result",
            "subtype": "success" if stop in ("end_turn", "max_tokens", "max_turn_requests") else stop,
            "is_error": False,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "duration_api_ms": 0,
            "num_turns": 1,
            "session_id": self._session_id,
            "total_cost_usd": 0.0,
            "usage": usage if isinstance(usage, dict) else {},
            "result": "".join(self._text_parts),
        })

    async def _request(self, method: str, params: dict[str, Any], *, timeout: float) -> Any:
        self._next_id += 1
        rid = self._next_id
        future = asyncio.get_running_loop().create_future()
        self._pending[rid] = future
        await self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(rid, None)

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        await self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def _write(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise CLIConnectionError("agent process is not running")
        proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await proc.stdin.drain()

    async def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        while True:
            line = await proc.stderr.readline()
            if not line:
                return
            self._stderr.append(line.decode("utf-8", errors="replace").rstrip())

    async def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            raw = line.decode("utf-8", errors="replace").strip()
            if not raw:
                continue
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                self._stderr.append(f"[non-json stdout] {raw[:200]}")
                continue
            if not isinstance(message, dict):
                continue
            if "id" in message and ("result" in message or "error" in message):
                self._resolve(message)
                continue
            if isinstance(message.get("method"), str) and message.get("id") is not None:
                await self._answer_request(message)
                continue
            if message.get("method") == "session/update":
                await self._translate_update(message.get("params") or {})

    def _resolve(self, message: dict[str, Any]) -> None:
        try:
            rid = int(message.get("id") or 0)
        except (TypeError, ValueError):
            return
        future = self._pending.get(rid)
        if future is None or future.done():
            return
        if "error" in message:
            error = message.get("error") or {}
            text = str(error.get("message") or error) if isinstance(error, dict) else str(error)
            future.set_exception(ProcessError(text, stderr="\n".join(self._stderr)))
        else:
            future.set_result(message.get("result"))

    async def _answer_request(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        rid = message.get("id")
        if method != "session/request_permission":
            await self._write({
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32601, "message": f"unsupported client method {method}"},
            })
            return
        option_id = await self._choose_permission(message.get("params") or {})
        await self._write({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {"outcome": {"outcome": "selected", "optionId": option_id}},
        })

    async def _choose_permission(self, params: dict[str, Any]) -> str:
        raw = params.get("options")
        options = [o for o in raw if isinstance(o, dict)] if isinstance(raw, list) else []
        if not options:
            return "reject"
        allow = next((o for o in options if str(o.get("kind")) == "allow_once"), None)
        allow = allow or next((o for o in options if str(o.get("kind") or "").startswith("allow")), None)
        deny = next((o for o in options if str(o.get("kind")) == "reject_once"), None)
        deny = deny or next((o for o in options if str(o.get("kind") or "").startswith("reject")), None)
        fallback = allow or deny or options[0]

        handler = getattr(self._options, "can_use_tool", None)
        if handler is None:
            return str(fallback.get("optionId"))
        tool_call = params.get("toolCall") or {}
        try:
            decision = handler(
                str(tool_call.get("title") or tool_call.get("kind") or "tool"),
                tool_call.get("rawInput") or {},
                None,
            )
            if hasattr(decision, "__await__"):
                decision = await decision
        except Exception:
            return str((deny or fallback).get("optionId"))
        return str(((allow or fallback) if isinstance(decision, PermissionResultAllow) else (deny or fallback)).get("optionId"))

    async def _translate_update(self, params: dict[str, Any]) -> None:
        update = params.get("update") or {}
        kind = update.get("sessionUpdate")
        session_id = self._session_id
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            content = update.get("content") or {}
            if content.get("type") != "text" or not content.get("text"):
                return
            text = str(content["text"])
            if kind == "agent_message_chunk":
                self._text_parts.append(text)
                block = {"type": "text", "text": text}
            else:
                block = {"type": "thinking", "thinking": text}
            await self._frame({
                "type": "assistant",
                "message": {"role": "assistant", "content": [block], "model": self._model},
                "session_id": session_id,
            })
            return
        if kind == "tool_call":
            await self._frame({
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{
                        "type": "tool_use",
                        "id": str(update.get("toolCallId") or ""),
                        "name": str(update.get("title") or update.get("kind") or "tool"),
                        "input": update.get("rawInput") or {},
                    }],
                    "model": self._model,
                },
                "session_id": session_id,
            })
            return
        if kind == "tool_call_update":
            if str(update.get("status") or "") not in ("completed", "failed"):
                return
            content = update.get("content")
            if isinstance(content, list):
                text = "".join(
                    str(item.get("text") or "")
                    for item in content
                    if isinstance(item, dict) and item.get("type") == "text"
                )
            elif isinstance(content, dict):
                text = str(content.get("text") or "")
            else:
                text = ""
            await self._frame({
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": str(update.get("toolCallId") or ""),
                        "content": text,
                        "is_error": str(update.get("status")) == "failed",
                    }],
                },
                "session_id": session_id,
            })
