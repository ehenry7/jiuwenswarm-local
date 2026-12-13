# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
"""Config-gated 429/5xx wait-and-retry policy.

openjiuwen's ``ModelAnomalyDetectionRail`` already waits and retries a 429, but
three of its limits are hard-coded and end a run instead of waiting: a
``Retry-After`` above 60s, quota-style provider text on a 429, and a retry
budget shared across the whole invoke. ``TransientRetryRail`` makes each of
them configurable while every default reproduces the upstream behaviour.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from openjiuwen.core.single_agent.rail.base import (
    MODEL_VISIBLE_OUTPUT_EMITTED_KEY,
    AgentCallbackContext,
    InvokeInputs,
)

from jiuwenswarm.agents.harness.common.rails.execution_guard.transient_retry_rail import (
    TransientRetryRail,
)


class _ProviderError(RuntimeError):
    """Stand-in for an SDK error carrying a status code and response headers."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response = SimpleNamespace(headers=dict(headers or {}))


def _ctx(exception: Exception | None = None) -> AgentCallbackContext:
    return AgentCallbackContext(
        agent=None,
        inputs=InvokeInputs(query="q", conversation_id="session-1"),
        exception=exception,
    )


def _requested_delay(ctx: AgentCallbackContext) -> float | None:
    request = ctx.consume_retry_request()
    return None if request is None else request.delay_seconds


def _rate_limited(retry_after: str | None = None) -> _ProviderError:
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return _ProviderError(
        "Error code: 429 - Too many requests", status_code=429, headers=headers
    )


# --- defaults reproduce the upstream policy -------------------------------


async def test_default_policy_keeps_the_quota_text_veto():
    rail = TransientRetryRail()
    ctx = _ctx(_ProviderError("Error code: 429 - quota exceeded", status_code=429))

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) is None


async def test_default_policy_keeps_the_sixty_second_ceiling():
    rail = TransientRetryRail()
    assert rail.max_retry_after_seconds is None
    assert rail.effective_max_retry_after == 60.0

    ctx = _ctx(_rate_limited("120"))
    await rail.on_model_exception(ctx)
    assert _requested_delay(ctx) is None


async def test_default_scope_is_invoke_and_budget_is_three():
    rail = TransientRetryRail()
    assert rail.transient_retry_scope == "invoke"
    assert rail.transient_max_retries == 3


async def test_provider_hint_under_the_ceiling_is_honored():
    rail = TransientRetryRail()
    ctx = _ctx(_rate_limited("5"))

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) == 5.0


async def test_backoff_grows_without_a_provider_hint():
    rail = TransientRetryRail()
    delays = []
    for _ in range(3):
        ctx = _ctx(_rate_limited())
        await rail.on_model_exception(ctx)
        delays.append(_requested_delay(ctx))

    assert delays == [2.0, 4.0, 8.0]


# --- fix 1: a 429 is retryable regardless of quota text --------------------


async def test_429_ignores_quota_text_when_enabled():
    rail = TransientRetryRail(retry_429_ignore_quota_text=True)
    ctx = _ctx(_ProviderError("Error code: 429 - quota exceeded", status_code=429))

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) == 2.0


async def test_quota_text_veto_still_applies_to_non_429():
    rail = TransientRetryRail(retry_429_ignore_quota_text=True)
    ctx = _ctx(
        _ProviderError("Error code: 402 - insufficient_quota", status_code=402)
    )

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) is None


async def test_client_error_is_never_retried():
    rail = TransientRetryRail(
        retry_429_ignore_quota_text=True, max_retry_after_seconds=300
    )
    ctx = _ctx(_ProviderError("Error code: 400 - invalid request", status_code=400))

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) is None


# --- fix 2: configurable Retry-After ceiling -------------------------------


async def test_extended_ceiling_waits_for_a_long_retry_after():
    rail = TransientRetryRail(max_retry_after_seconds=180)
    ctx = _ctx(_rate_limited("120"))

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) == 120.0


async def test_extended_ceiling_applies_to_server_errors():
    rail = TransientRetryRail(max_retry_after_seconds=300)
    ctx = _ctx(
        _ProviderError(
            "Error code: 503 - service unavailable",
            status_code=503,
            headers={"Retry-After": "120"},
        )
    )

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) == 120.0


async def test_lowered_ceiling_stops_before_the_provider_hint():
    rail = TransientRetryRail(max_retry_after_seconds=30)
    ctx = _ctx(_rate_limited("45"))

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) is None


async def test_ceiling_does_not_override_the_quota_text_veto():
    # The two switches stay independent: a long hint alone is not enough when
    # the response text still carries a quota marker.
    rail = TransientRetryRail(max_retry_after_seconds=300)
    ctx = _ctx(
        _ProviderError(
            "Error code: 429 - quota exceeded",
            status_code=429,
            headers={"Retry-After": "120"},
        )
    )

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) is None


@pytest.mark.parametrize("value", ["not-a-number", -5, float("inf"), True, None])
def test_invalid_ceiling_is_treated_as_unset(value):
    rail = TransientRetryRail(max_retry_after_seconds=value)

    assert rail.max_retry_after_seconds is None
    assert rail.effective_max_retry_after == 60.0


# --- fix 3: retry budget scope ---------------------------------------------


async def test_budget_stops_after_the_configured_attempts():
    rail = TransientRetryRail(transient_max_retries=2)
    delays = []
    for _ in range(3):
        ctx = _ctx(_rate_limited("5"))
        await rail.on_model_exception(ctx)
        delays.append(_requested_delay(ctx))

    assert delays == [5.0, 5.0, None]


async def test_invoke_scope_shares_the_budget_across_model_calls():
    rail = TransientRetryRail(transient_max_retries=2)
    for _ in range(2):
        ctx = _ctx(_rate_limited("5"))
        await rail.on_model_exception(ctx)

    # A new model call within the same invoke does not restore the budget.
    await rail.before_model_call(_ctx())
    ctx = _ctx(_rate_limited("5"))
    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) is None


async def test_model_call_scope_restores_the_budget_per_model_call():
    rail = TransientRetryRail(
        transient_max_retries=2, transient_retry_scope="model_call"
    )
    for _ in range(2):
        ctx = _ctx(_rate_limited("5"))
        await rail.on_model_exception(ctx)

    await rail.before_model_call(_ctx())
    ctx = _ctx(_rate_limited("5"))
    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) == 5.0


async def test_unknown_scope_falls_back_to_invoke():
    rail = TransientRetryRail(transient_retry_scope="per-call", transient_max_retries=1)
    assert rail.transient_retry_scope == "invoke"

    ctx = _ctx(_rate_limited("5"))
    await rail.on_model_exception(ctx)
    assert _requested_delay(ctx) == 5.0

    await rail.before_model_call(_ctx())
    exhausted = _ctx(_rate_limited("5"))
    await rail.on_model_exception(exhausted)
    assert _requested_delay(exhausted) is None


# --- inherited behaviour stays intact --------------------------------------


async def test_visible_output_still_blocks_a_retry():
    rail = TransientRetryRail(retry_429_ignore_quota_text=True)
    ctx = _ctx(_rate_limited("5"))
    ctx.extra[MODEL_VISIBLE_OUTPUT_EMITTED_KEY] = True

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) is None


async def test_stream_timeout_still_uses_the_backoff_schedule():
    rail = TransientRetryRail()
    ctx = _ctx(RuntimeError("LLM stream timeout"))

    await rail.on_model_exception(ctx)

    assert _requested_delay(ctx) == 0.5


# --- interaction with the runtime patch on the base class -------------------


async def test_runtime_patch_on_the_base_method_still_runs(monkeypatch):
    """A wrapper installed on the base class must stay effective."""
    from openjiuwen.harness.rails.model_anomaly_detection_rail import (
        ModelAnomalyDetectionRail,
    )

    seen: list[str] = []
    original = ModelAnomalyDetectionRail.on_model_exception

    async def wrapper(self, ctx):
        seen.append(type(self).__name__)
        await original(self, ctx)

    monkeypatch.setattr(ModelAnomalyDetectionRail, "on_model_exception", wrapper)
    rail = TransientRetryRail(retry_429_ignore_quota_text=True)
    ctx = _ctx(_ProviderError("Error code: 429 - quota exceeded", status_code=429))

    await rail.on_model_exception(ctx)

    assert seen == ["TransientRetryRail"]
    assert _requested_delay(ctx) == 2.0


async def test_dropped_stream_retry_survives_the_subclass():
    """The jiuwenmate patch retries a closed stream even after visible output."""
    from openjiuwen.harness.rails.model_anomaly_detection_rail import (
        ModelAnomalyDetectionRail,
    )
    from jiuwenswarm.server.jiuwenmate.dropped_stream_retry import (
        install_dropped_stream_retry,
    )

    original = ModelAnomalyDetectionRail.on_model_exception
    install_dropped_stream_retry()
    try:
        rail = TransientRetryRail()
        ctx = _ctx(
            RuntimeError(
                "RemoteProtocolError: peer closed connection without sending "
                "complete message body (incomplete chunked read)"
            )
        )
        ctx.extra[MODEL_VISIBLE_OUTPUT_EMITTED_KEY] = True

        await rail.on_model_exception(ctx)

        assert _requested_delay(ctx) == 1.0
    finally:
        ModelAnomalyDetectionRail.on_model_exception = original


# --- config plumbing --------------------------------------------------------


def test_from_config_reads_the_new_keys():
    rail = TransientRetryRail.from_config(
        {
            "enabled": True,
            "transient_max_retries": 4,
            "retry_429_ignore_quota_text": True,
            "max_retry_after_seconds": 120,
            "transient_retry_scope": "model_call",
        }
    )

    assert rail.transient_max_retries == 4
    assert rail.retry_429_ignore_quota_text is True
    assert rail.max_retry_after_seconds == 120.0
    assert rail.transient_retry_scope == "model_call"


def test_from_config_defaults_match_the_shipped_config():
    rail = TransientRetryRail.from_config({"enabled": True})

    assert rail.max_retries == 2
    assert rail.repeat_min_pattern_chars == 2
    assert rail.repeat_max_pattern_chars == 64
    assert rail.repeat_min_count == 6
    assert rail.repeat_min_total_chars == 160
    assert rail.repeat_window_chars == 1024
    assert rail.single_char_repeat_count == 100
    assert rail._tool_loop_compact.enabled is False
    assert rail.transient_max_retries == 3
    assert rail.retry_429_ignore_quota_text is False
    assert rail.max_retry_after_seconds is None
    assert rail.transient_retry_scope == "invoke"


def test_from_config_tolerates_a_non_mapping_section():
    rail = TransientRetryRail.from_config(None)

    assert rail.transient_max_retries == 3
    assert rail.transient_retry_scope == "invoke"
