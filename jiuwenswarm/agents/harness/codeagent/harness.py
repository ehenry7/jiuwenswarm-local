# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Harness provider that runs CodeAgent CLI over ACP as a JiuwenSwarm agent.

CodeAgent is a Claude-Code-compatible agent that exposes ACP instead of the
Anthropic SDK's stream-json transport. This provider owns the ACP session and
feeds openjiuwen's Claude turn accumulator, so the event and result shapes are
the ones the host already consumes.

One turn is one ACP prompt: the agent runs it to completion and the final
``result`` frame ends the turn. Steering is intentionally not advertised --
ACP has no queued-input channel here -- so the host delivers follow-ups as new
turns instead of folding them into a running one.
"""

from __future__ import annotations

from typing import Any

from openjiuwen.harness_protocol import (
    PROTOCOL_VERSION,
    HarnessCapability,
    HarnessCard,
    HarnessContext,
    ModelOption,
    ModelSelection,
    TurnError,
    TurnEventKind,
)
from openjiuwen.harness_providers.base import (
    PendingTurn,
    ProviderStartupError,
    SerializedTurnHarness,
    TurnTiming,
    interrupted_result,
    logger,
)
from openjiuwen.harness_providers.claudecode.mapping import ClaudeTurnAccumulator
from openjiuwen.harness_providers.inputs import harness_input_text

from . import types
from .acp import AcpSession
from .config import CodeAgentHarnessConfig

ADAPTER_VERSION = "0.1.0"
PROVIDER_NAME = "codeagent"


class CodeAgentHarness(SerializedTurnHarness):
    """Adapt one CodeAgent ACP session to harness protocol v1."""

    card = HarnessCard(
        name=PROVIDER_NAME,
        implementation_version=ADAPTER_VERSION,
        protocol_version=PROTOCOL_VERSION,
        compatible_protocol_versions=frozenset({PROTOCOL_VERSION}),
        capabilities=frozenset(
            {
                HarnessCapability.GRACEFUL_ABORT,
                HarnessCapability.PERSISTENT_SESSION,
                HarnessCapability.MCP_TOOLS,
                HarnessCapability.MODEL_SELECTION,
                HarnessCapability.MODEL_DISCOVERY,
            }
        ),
        optional_host_capabilities=frozenset(),
        fork_modes=frozenset(),
    )

    def __init__(self, config: CodeAgentHarnessConfig | None = None) -> None:
        """Bind the provider configuration; the agent starts on ``start``.

        Args:
            config: Provider-owned options; defaults discover ``codeagent``.
        """
        self._config = config or CodeAgentHarnessConfig()
        super().__init__(event_buffer_capacity=self._config.event_buffer_capacity)
        self._session: AcpSession | None = None
        self._active_model = self._config.model

    # -- provider hooks ----------------------------------------------------
    async def _open_session(self, context: HarnessContext) -> str | None:
        session = AcpSession.for_harness(
            cli_path=self._config.cli_path,
            cwd=context.cwd or self._config.cwd,
            env={**dict(self._config.env), **dict(context.env or {})},
            mcp_servers=getattr(context, "mcp_servers", None),
            model=self._active_model,
            permission_mode=self._config.permission_mode,
            system_prompt=context.system_prompt or self._config.system_prompt,
            handshake_timeout_s=self._config.handshake_timeout_s,
            prompt_timeout_s=self._config.prompt_timeout_s,
        )
        try:
            await session.start()
        except types.CLINotFoundError as exc:
            raise ProviderStartupError(
                str(exc),
                error=TurnError(message=str(exc), code="cli_not_found", category="configuration"),
            ) from exc
        except Exception as exc:  # noqa: BLE001 - startup failures are classified
            raise ProviderStartupError(
                f"{PROVIDER_NAME} session failed to start: {exc}",
                error=TurnError(message=str(exc), code=type(exc).__name__, category="sdk_error"),
            ) from exc
        self._session = session
        return session.session_id

    async def _close_session(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            await session.close()

    async def _execute_turn(self, turn: PendingTurn) -> tuple[TurnEventKind, Any]:
        session = self._session
        if session is None:
            raise RuntimeError("CodeAgent session is not open")
        timing = TurnTiming()
        accumulator = ClaudeTurnAccumulator(turn_id=turn.turn_id, sdk=types)
        try:
            await session.submit(harness_input_text(turn.content))
            async for frame in session.frames():
                message = types.parse_frame(frame)
                if message is None:
                    continue
                mapped = accumulator.consume(message)
                for event in mapped:
                    await self._emit(event.payload, turn=turn, item_id=event.item_id)
                if isinstance(message, types.ResultMessage):
                    break
        except Exception as exc:  # noqa: BLE001 - every turn must terminate
            logger.exception("[%s] turn %s failed", PROVIDER_NAME, turn.turn_id)
            error = TurnError(message=str(exc), code=type(exc).__name__, category="sdk_error")
            return TurnEventKind.FAILED, accumulator.build_failed_result(error, timing=timing)

        if turn.abort_requested:
            return TurnEventKind.ABORTED, interrupted_result(
                turn,
                provider_name=PROVIDER_NAME,
                timing=timing,
                messages=tuple(accumulator.messages),
                final_output=accumulator.last_text_output,
            )
        if not accumulator.has_result:
            error = TurnError(
                message=f"{PROVIDER_NAME} ended the turn without a result",
                code="missing_result",
                category="sdk_error",
            )
            return TurnEventKind.FAILED, accumulator.build_failed_result(error, timing=timing)
        return accumulator.build_terminal_result(turn=turn, timing=timing)

    async def _interrupt_turn(self, turn: PendingTurn, mode: Any) -> None:
        session = self._session
        if session is not None:
            await session.interrupt()

    async def _list_models(self) -> tuple[ModelOption, ...]:
        session = AcpSession.for_harness(
            cli_path=self._config.cli_path,
            cwd=self._config.cwd,
            env=dict(self._config.env),
            mcp_servers=None,
            model=self._active_model,
            permission_mode=self._config.permission_mode,
            system_prompt=None,
            handshake_timeout_s=self._config.handshake_timeout_s,
            prompt_timeout_s=self._config.prompt_timeout_s,
        )
        await session.start()
        try:
            return model_options(session.server_info())
        finally:
            await session.close()

    async def _apply_model_selection(self, selection: ModelSelection) -> None:
        if selection.model:
            self._active_model = selection.model


def model_options(server_info: dict[str, Any] | None) -> tuple[ModelOption, ...]:
    """Map the ACP model catalog onto protocol model options.

    Args:
        server_info: ``AcpSession.server_info()`` of a connected session.

    Returns:
        One option per catalog entry, in agent order.
    """
    raw = (server_info or {}).get("models")
    if not isinstance(raw, list):
        return ()
    options: list[ModelOption] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        model_id = entry.get("value")
        if not isinstance(model_id, str) or not model_id:
            continue
        options.append(
            ModelOption(
                model_id=model_id,
                display_name=str(entry.get("displayName") or ""),
                description=str(entry.get("description") or ""),
                is_default=bool(entry.get("is_default")),
            )
        )
    return tuple(options)


__all__ = ["CodeAgentHarness", "PROVIDER_NAME", "model_options"]
