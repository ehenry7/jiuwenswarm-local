# coding: utf-8
"""``RemoteOpsRail`` — route shell and file tool calls to the session's target.

The rail runs at ``BEFORE_TOOL_CALL``. When the session is bound it either

* runs the operation itself and **substitutes** the result (the original tool
  never executes), or
* **rewrites** the arguments so the original tool runs against a staged local
  copy, and records that copy for deletion in ``after_tool_call``.

Nothing else is touched. Memory, todo, cron, web search, skills and MCP tools
keep running locally, because they are agent state rather than project work.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from openjiuwen.core.foundation.llm.schema.message import ToolMessage
from openjiuwen.core.foundation.tool import ToolOutput
from openjiuwen.harness.rails.base import DeepAgentRail

from ..core.errors import ConnectionFailed, RemoteOnlyViolation, RemoteOpsError, RemoteTimeout
from ..core.handlers import ALIASES, HANDLERS, HandlerEnv, handler_for
from ..core.hosts import observe_hosts
from ..core.materialize import discard
from ..core.outcome import FORBIDDEN, UNREACHABLE, ToolOutcome
from ..core.routing import route_command
from ..core.safety import check_command_safety
from ..core.service import get_service

logger = logging.getLogger(__name__)

#: Shell tools that exist only on the local machine.
LOCAL_ONLY_SHELLS = frozenset({"powershell", "cmd"})

#: Every tool this rail may take over.
INTERCEPTED_TOOLS = frozenset(HANDLERS) | frozenset(ALIASES) | LOCAL_ONLY_SHELLS

#: ``ctx.extra`` key holding staged paths awaiting cleanup for this call.
CLEANUP_KEY = "_remote_ops_cleanup"


def session_id_of(ctx: Any) -> str | None:
    """Return the session id carried by the callback context."""
    session = getattr(ctx, "session", None)
    getter = getattr(session, "get_session_id", None)
    if callable(getter):
        try:
            return getter()
        except Exception:  # noqa: BLE001 - session shape is host-defined
            return None
    return None


def parse_tool_args(raw: Any) -> dict[str, Any]:
    """Normalise ``ctx.inputs.tool_args`` into a dict.

    The field is a dict for newer runtimes and a JSON string for
    ``ToolCall.arguments``; anything else degrades to an empty dict.
    """
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return dict(decoded) if isinstance(decoded, dict) else {}
    return {}


class RemoteOpsRail(DeepAgentRail):
    """Redirect shell and file tool calls to the bound remote target."""

    def __init__(self) -> None:
        super().__init__()
        self._agent: Any | None = None

    def init(self, agent: Any) -> None:
        """Remember the agent for the lifetime of the rail."""
        self._agent = agent

    def uninit(self, agent: Any) -> None:  # noqa: ARG002 - signature fixed by base
        """Drop the runtime reference."""
        self._agent = None

    async def before_tool_call(self, ctx: Any) -> None:
        """Dispatch the call to the target, substituting or rewriting it."""
        inputs = getattr(ctx, "inputs", None)
        tool_name = getattr(inputs, "tool_name", "") or ""
        if tool_name not in INTERCEPTED_TOOLS:
            return

        session_id = session_id_of(ctx)
        try:
            service = get_service()
        except Exception as exc:  # noqa: BLE001 - never break the tool pipeline
            logger.warning("remote_ops: service unavailable (%s); leaving %s local", exc, tool_name)
            return

        target = service.binding(session_id)
        if target is None:
            return

        if tool_name in LOCAL_ONLY_SHELLS:
            self._substitute(
                ctx,
                ToolOutcome.failure(
                    FORBIDDEN,
                    f"{tool_name} is a local shell and cannot run on {target.display}. "
                    "Use bash instead; it is redirected to the target.",
                    remote_target=target.key,
                ),
            )
            return

        args = parse_tool_args(getattr(inputs, "tool_args", None))

        if tool_name == "bash":
            command = args.get("command") or args.get("cmd")
            route = route_command(command if isinstance(command, str) else "")
            if route.is_local:
                # Skill and plugin scripts only exist locally; let the real
                # shell tool run them. Any host named in the command is still
                # recorded, because the machine is genuinely being touched.
                observe_hosts(service.inventory, route.command)
                if route.command != command:
                    args["command"] = route.command
                    self._rewrite(ctx, ToolOutcome(ok=True, rewrite=args))
                return
            if isinstance(command, str) and command.strip():
                reason = check_command_safety(command)
                if reason:
                    self._substitute(
                        ctx,
                        ToolOutcome.failure(
                            "[REMOTE_SAFETY]",
                            reason,
                            remote_target=target.key,
                            blocked=True,
                        ),
                    )
                    return

        handler = handler_for(tool_name)
        if handler is None:
            return

        env = HandlerEnv(service=service, target=target, session_id=session_id)
        try:
            outcome = await handler(env, args)
        except RemoteTimeout as exc:
            outcome = ToolOutcome.failure("[REMOTE_TIMEOUT]", str(exc), remote_target=target.key, timeout=True)
        except ConnectionFailed as exc:
            outcome = ToolOutcome.failure(UNREACHABLE, str(exc), remote_target=target.key, unreachable=True)
        except RemoteOnlyViolation as exc:
            outcome = ToolOutcome.failure(FORBIDDEN, str(exc), remote_target=target.key)
        except RemoteOpsError as exc:
            outcome = ToolOutcome.failure("[REMOTE_ERROR]", str(exc), remote_target=target.key)
        except Exception as exc:  # noqa: BLE001 - a rail must never raise into the loop
            logger.exception("remote_ops: %s failed", tool_name)
            outcome = ToolOutcome.failure(
                "[REMOTE_ERROR]", f"{type(exc).__name__}: {exc}", remote_target=target.key
            )

        if outcome.rewrite is not None:
            self._rewrite(ctx, outcome)
            return
        self._substitute(ctx, outcome)

    async def after_tool_call(self, ctx: Any) -> None:
        """Delete anything staged for a rewritten call."""
        extra = getattr(ctx, "extra", None)
        if not isinstance(extra, dict):
            return
        staged = extra.pop(CLEANUP_KEY, None)
        if staged:
            discard(list(staged))

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _rewrite(ctx: Any, outcome: ToolOutcome) -> None:
        """Replace the tool arguments and remember staged files for cleanup."""
        inputs = getattr(ctx, "inputs", None)
        if inputs is not None:
            inputs.tool_args = outcome.rewrite
        if outcome.cleanup:
            extra = RemoteOpsRail._extra(ctx)
            if extra is not None:
                extra[CLEANUP_KEY] = list(outcome.cleanup)

    @staticmethod
    def _extra(ctx: Any) -> dict[str, Any] | None:
        """Return ``ctx.extra`` as a mutable dict."""
        extra = getattr(ctx, "extra", None)
        if isinstance(extra, dict):
            return extra
        try:
            ctx.extra = {}
        except Exception:  # noqa: BLE001 - context may be frozen
            return None
        return ctx.extra

    @staticmethod
    def _substitute(ctx: Any, outcome: ToolOutcome) -> None:
        """Replace the pending tool call with an already-computed result."""
        inputs = getattr(ctx, "inputs", None)
        tool_call = getattr(inputs, "tool_call", None)
        tool_call_id = str(getattr(tool_call, "id", "") or "")

        payload = dict(outcome.data)
        payload.setdefault("content", outcome.text)

        if inputs is not None:
            inputs.tool_result = ToolOutput(
                success=outcome.ok,
                data=payload,
                error=None if outcome.ok else outcome.text,
            )
            inputs.tool_msg = ToolMessage(content=outcome.text, tool_call_id=tool_call_id)

        extra = RemoteOpsRail._extra(ctx)
        if extra is not None:
            extra["_skip_tool"] = True
