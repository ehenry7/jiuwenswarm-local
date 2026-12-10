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
    def __init__(self, result=None, error: Exception | None = None) -> None:
        self.calls: list[tuple[list[str], str]] = []
        self._result = result
        self._error = error

    async def translate(self, texts, *, target="en"):
        self.calls.append((texts, target))
        if self._error is not None:
            raise self._error
        return self._result


def _install(monkeypatch, translator) -> None:
    monkeypatch.setattr(marketplace_translation, "MarketplaceTranslator", lambda: translator)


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
async def test_missing_params_is_a_bad_request(monkeypatch):
    translator = _Translator(result=[])
    _install(monkeypatch, translator)
    ctx = _Ctx(None)

    await marketplace_translation.handle_marketplace_translate(ctx)

    assert ctx.sink.response.payload["code"] == "TRANSLATION_BAD_REQUEST"
