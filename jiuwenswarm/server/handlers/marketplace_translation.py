# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Translate marketplace display strings on demand.

The Web UI asks for translations only for the cards currently on screen, so the
AgentServer stays the single place that owns model credentials and the cache.
"""

from __future__ import annotations

import logging

from jiuwenswarm.common.schema.agent import AgentResponse
from jiuwenswarm.server.context import RequestContext
from jiuwenswarm.server.runtime.marketplace.translation import (
    DEFAULT_TARGET,
    MarketplaceTranslator,
    TranslationError,
)

logger = logging.getLogger(__name__)


async def handle_marketplace_translate(ctx: RequestContext) -> None:
    """Return one translation per requested string, preserving order."""
    request = ctx.request
    params = request.params if isinstance(request.params, dict) else {}
    texts = params.get("texts")
    target = str(params.get("target") or DEFAULT_TARGET).strip() or DEFAULT_TARGET
    model_alias = str(params.get("model") or "").strip()

    try:
        if not isinstance(texts, list) or not all(isinstance(item, str) for item in texts):
            raise ValueError("texts must be a list of strings")
        translator = MarketplaceTranslator(model_alias=model_alias or None)
        translated = await translator.translate(texts, target=target)
        ok = True
        payload = {"translations": translated, "target": target}
        if translator.untranslated:
            # Some strings kept their source text, typically because the model
            # quota was exhausted. Say so, so the client can come back instead
            # of treating an untranslated page as final.
            payload["partial"] = True
            payload["untranslated"] = translator.untranslated
    except TranslationError as exc:
        ok = False
        payload = {"code": "TRANSLATION_UNAVAILABLE", "error": str(exc)}
    except (ValueError, TypeError) as exc:
        ok = False
        payload = {"code": "TRANSLATION_BAD_REQUEST", "error": str(exc)}
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("[marketplace.translate] failed")
        ok = False
        payload = {"code": "TRANSLATION_FAILED", "error": str(exc)}

    await ctx.sink.send_response(
        AgentResponse(
            request_id=request.request_id,
            channel_id=request.channel_id,
            ok=ok,
            payload=payload,
            metadata=request.metadata,
        )
    )
