# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Handler contract for ``marketplace.translate`` (no server, no network)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from jiuwenswarm.server.handlers import marketplace_translation
from jiuwenswarm.server.runtime.marketplace.translation import TranslationError

ZH = "\u8702\u7fa4\u6280\u80fd"


class _Sink:
    def __init__(self) -> None:
        self.response = None

    async def send_response(self, response) -> None:
        self.response = response


class _Ctx:
    def __init__(self, params) -> None:
        self.request = SimpleNamespace(
            request_id="req-1",
            channel_id="chan-1",
            params=params,
            metadata={},
        )
        self.sink = _Sink()


class _Translator:
    def __init__(self, result=None, error: Exception | None = None, untranslated: int = 0) -> None:
        self.calls: list[tuple[list[str], str]] = []
        self._result = result
        self._error = error
        self.untranslated = untranslated

    async def translate(self, texts, *, target="en"):
        self.calls.append((texts, target))
        if self._error is not None:
            raise self._error
        return self._result


def _install(monkeypatch, translator) -> None:
    monkeypatch.setattr(
        marketplace_translation,
        "MarketplaceTranslator",
        lambda **kwargs: translator,
    )


@pytest.mark.asyncio
async def test_returns_one_translation_per_input(monkeypatch):
    translator = _Translator(result=["swarmskill-creator"])
    _install(monkeypatch, translator)
    ctx = _Ctx({"texts": [ZH], "target": "en"})

    await marketplace_translation.handle_marketplace_translate(ctx)

    response = ctx.sink.response
    assert translator.calls == [([ZH], "en")]
    assert response.ok is True
    assert response.payload == {"translations": ["swarmskill-creator"], "target": "en"}
    assert response.request_id == "req-1"
    assert response.channel_id == "chan-1"


@pytest.mark.asyncio
async def test_defaults_to_english(monkeypatch):
    translator = _Translator(result=["skill"])
    _install(monkeypatch, translator)

    await marketplace_translation.handle_marketplace_translate(_Ctx({"texts": [ZH]}))

    assert translator.calls == [([ZH], "en")]


@pytest.mark.asyncio
async def test_rejects_non_list_payload(monkeypatch):
    translator = _Translator(result=[])
    _install(monkeypatch, translator)
    ctx = _Ctx({"texts": ZH})

    await marketplace_translation.handle_marketplace_translate(ctx)

    response = ctx.sink.response
    assert response.ok is False
    assert response.payload["code"] == "TRANSLATION_BAD_REQUEST"
    assert translator.calls == []


@pytest.mark.asyncio
async def test_missing_model_reports_unavailable(monkeypatch):
    _install(monkeypatch, _Translator(error=TranslationError("no model is configured")))
    ctx = _Ctx({"texts": [ZH]})

    await marketplace_translation.handle_marketplace_translate(ctx)

    response = ctx.sink.response
    assert response.ok is False
    assert response.payload["code"] == "TRANSLATION_UNAVAILABLE"
    assert "no model" in response.payload["error"]


@pytest.mark.asyncio
async def test_unexpected_failure_is_reported_not_raised(monkeypatch):
    _install(monkeypatch, _Translator(error=RuntimeError("socket closed")))
    ctx = _Ctx({"texts": [ZH]})

    await marketplace_translation.handle_marketplace_translate(ctx)

    response = ctx.sink.response
    assert response.ok is False
    assert response.payload["code"] == "TRANSLATION_FAILED"


@pytest.mark.asyncio
async def test_partial_batch_is_flagged_for_a_retry(monkeypatch):
    """A quota-limited batch still answers, but the client must be told."""
    translator = _Translator(result=["skill", ZH], untranslated=1)
    _install(monkeypatch, translator)
    ctx = _Ctx({"texts": [ZH, ZH], "target": "en"})

    await marketplace_translation.handle_marketplace_translate(ctx)

    response = ctx.sink.response
    assert response.ok is True
    assert response.payload["translations"] == ["skill", ZH]
    assert response.payload["partial"] is True
    assert response.payload["untranslated"] == 1


@pytest.mark.asyncio
async def test_complete_batch_is_not_flagged(monkeypatch):
    _install(monkeypatch, _Translator(result=["skill"]))
    ctx = _Ctx({"texts": [ZH]})

    await marketplace_translation.handle_marketplace_translate(ctx)

    assert "partial" not in ctx.sink.response.payload


@pytest.mark.asyncio
async def test_missing_params_is_a_bad_request(monkeypatch):
    translator = _Translator(result=[])
    _install(monkeypatch, translator)
    ctx = _Ctx(None)

    await marketplace_translation.handle_marketplace_translate(ctx)

    assert ctx.sink.response.payload["code"] == "TRANSLATION_BAD_REQUEST"


@pytest.mark.asyncio
async def test_translator_model_alias_is_forwarded(monkeypatch):
    captured: dict[str, object] = {}

    class _RecordingTranslator(_Translator):
        def __init__(self, result=None, error=None, **kwargs) -> None:
            super().__init__(result=result, error=error)
            captured.update(kwargs)

    translator = _RecordingTranslator(result=["swarmskill-creator"])
    monkeypatch.setattr(
        marketplace_translation,
        "MarketplaceTranslator",
        lambda **kwargs: _RecordingTranslator(result=["swarmskill-creator"], **kwargs),
    )
    ctx = _Ctx({"texts": [ZH], "target": "en", "model": "glm-5.3-flash"})

    await marketplace_translation.handle_marketplace_translate(ctx)

    assert captured.get("model_alias") == "glm-5.3-flash"
    assert ctx.sink.response.ok is True
