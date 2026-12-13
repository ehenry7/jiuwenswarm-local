# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Configurable transient-provider retry policy.

openjiuwen's ``ModelAnomalyDetectionRail`` already waits and retries a 429 (or
408/409/5xx): it honours the provider's ``Retry-After`` hint, otherwise backs
off exponentially, and gives up after ``transient_max_retries`` attempts.
Three of its limits are hard-coded and end a run instead of waiting:

* a ``Retry-After`` above 60s is treated as "do not retry", so a per-minute
  quota window that answers ``Retry-After: 120`` kills the turn;
* provider text such as ``quota exceeded`` vetoes the retry even when the
  status code is 429;
* the retry budget is per ``invoke``, so a long turn that hits three separate
  rate limits stops on the fourth one.

This rail keeps the upstream classifier as the source of truth and only
re-decides those three points, each behind a config key that defaults to the
upstream behaviour:

``retry_429_ignore_quota_text``
    Retry a 429 even when the response text carries a quota marker. An explicit
    ``x-should-retry: false`` (or a model-group client decision saying no
    deployment is usable) is still respected.
``max_retry_after_seconds``
    Replace the built-in 60s ceiling in both directions: a 503 that asks for
    120s is waited out once the ceiling allows it, and a lower value caps a
    hint openjiuwen would otherwise accept.
``transient_retry_scope``
    ``invoke`` (default) keeps one budget per agent invoke; ``model_call``
    gives every model call its own budget.

Every default reproduces the upstream behaviour, so enabling the rail with no
extra keys changes nothing.

openjiuwen always decides first and this rail only adds retries on top, so a
runtime patch installed on ``ModelAnomalyDetectionRail.on_model_exception``
(the jiuwenmate dropped-stream retry) keeps working for this subclass.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Mapping

from openjiuwen.core.single_agent.rail.base import (
    MODEL_VISIBLE_OUTPUT_EMITTED_KEY,
    AgentCallbackContext,
)
from openjiuwen.harness.rails.model_anomaly_detection_rail import (
    ModelAnomalyDetectionRail,
    _NON_RETRYABLE_TEXT_MARKERS,
    _classify_transient_failure,
)

from jiuwenswarm.common.utils import logger

# Mirrors openjiuwen's own ceiling; used when the config leaves it unset.
_BASE_RETRY_AFTER_CEILING = 60.0
_RETRYABLE_STATUS_CODES = frozenset({408, 409, 429})
_RATE_LIMITED_STATUS = 429
_SCOPE_INVOKE = "invoke"
_SCOPE_MODEL_CALL = "model_call"
_VALID_SCOPES = (_SCOPE_INVOKE, _SCOPE_MODEL_CALL)
_MAX_CHAIN_DEPTH = 16


@dataclass(frozen=True)
class _Decision:
    """A retry decision the inherited ``_request_transient_retry`` can consume."""

    retryable: bool
    status_code: int | None = None
    retry_after_seconds: float | None = None


def _exception_chain(error: BaseException | None) -> list[BaseException]:
    """Walk cause/context links without looping or leaking provider payloads."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    current = error
    while (
        isinstance(current, BaseException)
        and id(current) not in seen
        and len(chain) < _MAX_CHAIN_DEPTH
    ):
        seen.add(id(current))
        chain.append(current)
        cause = current.__cause__
        if not isinstance(cause, BaseException) and not current.__suppress_context__:
            cause = current.__context__
        current = cause if isinstance(cause, BaseException) else None
    return chain


def _coerce_status(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 100 <= value <= 599 else None
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if 100 <= parsed <= 599 else None
    return None


def _status_code(error: BaseException | None) -> int | None:
    """Return the deepest available HTTP status, never provider text."""
    status = None
    for node in _exception_chain(error):
        for attr in ("status_code", "status"):
            code = _coerce_status(getattr(node, attr, None))
            if code is not None:
                status = code
        details = getattr(node, "details", None)
        if isinstance(details, Mapping):
            code = _coerce_status(details.get("status_code"))
            if code is not None:
                status = code
    return status


def _headers(error: BaseException | None) -> Any:
    """Read exception or response headers without touching the body."""
    for node in _exception_chain(error):
        headers = getattr(node, "headers", None)
        if headers is not None:
            return headers
        response = getattr(node, "response", None)
        headers = getattr(response, "headers", None)
        if headers is not None:
            return headers
    return None


def _header_value(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    wanted = name.lower()
    getter = getattr(headers, "get", None)
    if callable(getter):
        for key in (name, wanted):
            try:
                value = getter(key)
            except Exception:
                value = None
            if value not in (None, ""):
                return str(value).strip()
    items = getattr(headers, "items", None)
    if not callable(items):
        return None
    try:
        pairs = list(items())
    except Exception:
        return None
    for key, value in pairs:
        if str(key).lower() == wanted and value not in (None, ""):
            return str(value).strip()
    return None


def _non_negative(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def _retry_after_seconds(headers: Any) -> float | None:
    """Parse ``retry-after-ms``, ``Retry-After`` seconds, or an HTTP-date."""
    milliseconds = _header_value(headers, "retry-after-ms")
    if milliseconds is not None:
        parsed = _non_negative(milliseconds)
        if parsed is not None:
            return parsed / 1000.0

    value = _header_value(headers, "retry-after")
    if value is None:
        return None

    seconds = _non_negative(value)
    if seconds is not None:
        return seconds

    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError, IndexError):
        return None
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        return max(0.0, moment.timestamp() - time.time())
    except (OSError, OverflowError, ValueError):
        return None


def _x_should_retry_false(headers: Any) -> bool:
    value = _header_value(headers, "x-should-retry")
    return value is not None and value.strip().lower() == "false"


def _text_blocked(error: BaseException | None) -> bool:
    """Reuse openjiuwen's own non-retryable text markers."""
    message = " ".join(str(node) for node in _exception_chain(error)).lower()
    return any(marker in message for marker in _NON_RETRYABLE_TEXT_MARKERS)


def _is_retryable_status(status: int | None) -> bool:
    return status is not None and (
        status in _RETRYABLE_STATUS_CODES or status >= 500
    )


def _normalize_ceiling(value: Any) -> float | None:
    """Return a usable ceiling, or ``None`` to inherit the built-in 60s."""
    if value is None:
        return None
    if isinstance(value, bool):
        logger.warning(
            "[TransientRetryRail] max_retry_after_seconds=%r is not a number; "
            "using the built-in 60s ceiling",
            value,
        )
        return None
    parsed = _non_negative(value)
    if parsed is None:
        logger.warning(
            "[TransientRetryRail] max_retry_after_seconds=%r must be a finite "
            "non-negative number; using the built-in 60s ceiling",
            value,
        )
        return None
    return parsed


def _normalize_scope(value: Any) -> str:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in _VALID_SCOPES:
            return normalized
    logger.warning(
        "[TransientRetryRail] unknown transient_retry_scope=%r; using %r",
        value,
        _SCOPE_INVOKE,
    )
    return _SCOPE_INVOKE


class TransientRetryRail(ModelAnomalyDetectionRail):
    """Anomaly rail with a configurable 429/5xx wait-and-retry policy."""

    def __init__(
        self,
        *,
        retry_429_ignore_quota_text: bool = False,
        max_retry_after_seconds: float | None = None,
        transient_retry_scope: str = _SCOPE_INVOKE,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.retry_429_ignore_quota_text = bool(retry_429_ignore_quota_text)
        self.max_retry_after_seconds = _normalize_ceiling(max_retry_after_seconds)
        self.transient_retry_scope = _normalize_scope(transient_retry_scope)

    @classmethod
    def from_config(cls, rail_config: Mapping[str, Any] | None) -> "TransientRetryRail":
        """Build from an ``execution_guard.model_anomaly_detection_rail`` section."""
        config: Mapping[str, Any] = rail_config if isinstance(rail_config, Mapping) else {}
        return cls(
            max_retries=config.get("max_retries", 2),
            repeat_min_pattern_chars=config.get("repeat_min_pattern_chars", 2),
            repeat_max_pattern_chars=config.get("repeat_max_pattern_chars", 64),
            repeat_min_count=config.get("repeat_min_count", 6),
            repeat_min_total_chars=config.get("repeat_min_total_chars", 160),
            repeat_window_chars=config.get("repeat_window_chars", 1024),
            single_char_repeat_count=config.get("single_char_repeat_count", 100),
            tool_loop_compact=config.get("tool_loop_compact"),
            transient_max_retries=config.get("transient_max_retries", 3),
            retry_429_ignore_quota_text=config.get("retry_429_ignore_quota_text", False),
            max_retry_after_seconds=config.get("max_retry_after_seconds"),
            transient_retry_scope=config.get("transient_retry_scope", _SCOPE_INVOKE),
        )

    @property
    def effective_max_retry_after(self) -> float:
        ceiling = self.max_retry_after_seconds
        return _BASE_RETRY_AFTER_CEILING if ceiling is None else ceiling

    async def before_model_call(self, ctx: AgentCallbackContext) -> None:
        """Give each model call its own retry budget when configured."""
        if self.transient_retry_scope == _SCOPE_MODEL_CALL:
            self.transient_retry_count = 0
        await super().before_model_call(ctx)

    async def on_model_exception(self, ctx: AgentCallbackContext) -> None:
        """Let openjiuwen decide first, then widen only what the config allows."""
        # A ceiling below the built-in 60s has to veto a hint openjiuwen would
        # otherwise accept, so it is checked before delegating.
        ceiling = self.effective_max_retry_after
        if self.max_retry_after_seconds is not None:
            hint = _retry_after_seconds(_headers(ctx.exception))
            if hint is not None and hint > ceiling:
                logger.warning(
                    "[TransientRetryRail] configured ceiling %.0fs refuses the "
                    "%.2fs provider retry delay",
                    ceiling,
                    hint,
                )
                return

        # Resolved on the base class on purpose: ``install_dropped_stream_retry``
        # wraps ``ModelAnomalyDetectionRail.on_model_exception`` at runtime, and
        # going through the base keeps that patch effective for this subclass.
        attempts_before = self.transient_retry_count
        await ModelAnomalyDetectionRail.on_model_exception(self, ctx)

        if getattr(ctx, "_retry_request", None) is not None:
            return  # openjiuwen already scheduled a retry.
        if attempts_before >= self.transient_max_retries:
            return  # the transient budget is spent; do not resurrect it.
        # A partially delivered answer must not be sent twice.
        if ctx.extra.get(MODEL_VISIBLE_OUTPUT_EMITTED_KEY):
            return
        if (
            self._is_repeat_exception(ctx.exception)
            or self._is_stream_timeout_exception(ctx.exception)
        ):
            return  # repeat/stream anomalies keep openjiuwen's own budget.

        decision = self._decide(ctx.exception)
        if (
            decision.retry_after_seconds is not None
            and decision.retry_after_seconds > ceiling
        ):
            return  # openjiuwen already reported the refused delay.
        if decision.retryable:
            if decision.retry_after_seconds is not None:
                logger.info(
                    "[TransientRetryRail] waiting %.2fs for a provider rate limit "
                    "(configured ceiling %.0fs)",
                    decision.retry_after_seconds,
                    ceiling,
                )
            self._request_transient_retry(ctx, decision)

    def _decide(self, error: BaseException | None) -> _Decision:
        """Re-decide the three configurable points on top of openjiuwen's policy."""
        if error is None:
            return _Decision(retryable=False)

        headers = _headers(error)
        if _x_should_retry_false(headers):
            return _Decision(False, _status_code(error), _retry_after_seconds(headers))

        base = _classify_transient_failure(error)
        status = base.status_code if base.status_code is not None else _status_code(error)
        retry_after = (
            base.retry_after_seconds
            if base.retry_after_seconds is not None
            else _retry_after_seconds(headers)
        )

        if base.retryable:
            return _Decision(True, status, retry_after)

        # Upstream said no. Only two refusals are ours to revisit: a quota-style
        # text veto on a 429, and a Retry-After above its built-in 60s ceiling.
        if not _is_retryable_status(status):
            return _Decision(False, status, retry_after)

        if _text_blocked(error):
            return _Decision(
                self.retry_429_ignore_quota_text and status == _RATE_LIMITED_STATUS,
                status,
                retry_after,
            )

        if retry_after is not None and retry_after > _BASE_RETRY_AFTER_CEILING:
            # The ceiling gate in ``on_model_exception`` makes the final call.
            return _Decision(True, status, retry_after)

        return _Decision(False, status, retry_after)
