# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Offline coverage for marketplace metadata translation and its cache."""

from __future__ import annotations

import json

import pytest

from jiuwenswarm.server.runtime.marketplace.translation import (
    CHUNK_ITEMS,
    MarketplaceTranslator,
    TranslationError,
    cache_key,
    has_cjk,
)

ZH_ONE = "\u8702\u7fa4\u6280\u80fd\u81ea\u52a8\u751f\u6210\u4e13\u5bb6"
ZH_SKILL = "\u8702\u7fa4\u6280\u80fd"
ZH_TEAM = "\u56e2\u961f\u6280\u80fd"


class _Recorder:
    """Stand-in model bridge that records batches and answers deterministically."""

    def __init__(self, mapper=None):
        self.batches: list[list[str]] = []
        self._mapper = mapper or (lambda text: f"EN({text})")

    async def __call__(self, texts, target):
        self.batches.append(list(texts))
        return [self._mapper(text) for text in texts]


def _translator(tmp_path, recorder, **kwargs):
    return MarketplaceTranslator(
        cache_dir=tmp_path / "translations", completer=recorder, **kwargs
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (ZH_ONE, True),
        ("swarmskill-creator", False),
        ("Creates, converts or modifies (\u591a\u89d2\u8272\u56e2\u961f)", True),
        ("", False),
        ("Pure ASCII description", False),
    ],
)
def test_has_cjk_detects_only_chinese(text, expected):
    assert has_cjk(text) is expected


@pytest.mark.asyncio
async def test_non_chinese_text_never_reaches_the_model(tmp_path):
    recorder = _Recorder()
    translator = _translator(tmp_path, recorder)

    result = await translator.translate(["swarmskill-creator", "connector-hub"])

    assert result == ["swarmskill-creator", "connector-hub"]
    assert recorder.batches == []


@pytest.mark.asyncio
async def test_chinese_text_is_translated_in_place(tmp_path):
    recorder = _Recorder()
    translator = _translator(tmp_path, recorder)

    result = await translator.translate(["swarm-creator", ZH_ONE])

    assert result == ["swarm-creator", f"EN({ZH_ONE})"]
    assert recorder.batches == [[ZH_ONE]]


@pytest.mark.asyncio
async def test_translation_is_cached_across_instances(tmp_path):
    recorder = _Recorder()
    first = _translator(tmp_path, recorder)
    await first.translate([ZH_ONE])

    second_recorder = _Recorder()
    second = _translator(tmp_path, second_recorder)
    result = await second.translate([ZH_ONE])

    assert result == [f"EN({ZH_ONE})"]
    assert second_recorder.batches == [], "cache hit must not call the model"


@pytest.mark.asyncio
async def test_duplicate_strings_cost_one_translation(tmp_path):
    recorder = _Recorder()
    translator = _translator(tmp_path, recorder)

    result = await translator.translate([ZH_SKILL, ZH_SKILL, ZH_SKILL])

    assert result == [f"EN({ZH_SKILL})"] * 3
    assert recorder.batches == [[ZH_SKILL]]


@pytest.mark.asyncio
async def test_large_batches_are_chunked(tmp_path):
    recorder = _Recorder()
    translator = _translator(tmp_path, recorder)
    texts = [f"\u6280\u80fd\u6761\u76ee{i}" for i in range(CHUNK_ITEMS + 5)]

    result = await translator.translate(texts)

    assert len(recorder.batches) == 2
    assert len(recorder.batches[0]) == CHUNK_ITEMS
    assert len(recorder.batches[1]) == 5
    assert result == [f"EN({text})" for text in texts]


@pytest.mark.asyncio
async def test_wrong_payload_shape_keeps_source_text(tmp_path):
    class Broken:
        async def __call__(self, texts, target):
            return []

    translator = _translator(tmp_path, Broken())

    result = await translator.translate([ZH_SKILL, ZH_TEAM])

    assert result == [ZH_SKILL, ZH_TEAM]


@pytest.mark.asyncio
async def test_malformed_batch_is_retried_in_halves(tmp_path):
    """A malformed long batch must not lose every string in it."""

    class HalfBroken:
        def __init__(self) -> None:
            self.sizes: list[int] = []

        async def __call__(self, texts, target):
            self.sizes.append(len(texts))
            if len(texts) > 1:
                return ["only-one"]
            return [f"EN({texts[0]})"]

    recorder = HalfBroken()
    translator = _translator(tmp_path, recorder)

    result = await translator.translate([ZH_SKILL, ZH_TEAM])

    assert result == [f"EN({ZH_SKILL})", f"EN({ZH_TEAM})"]
    assert recorder.sizes == [2, 1, 1]


@pytest.mark.asyncio
async def test_provider_error_keeps_source_text(tmp_path):
    class Failing:
        async def __call__(self, texts, target):
            raise TranslationError("provider down")

    translator = _translator(tmp_path, Failing())

    assert await translator.translate([ZH_SKILL]) == [ZH_SKILL]


@pytest.mark.asyncio
async def test_empty_translation_is_not_cached(tmp_path):
    class Empty:
        async def __call__(self, texts, target):
            return ["" for _ in texts]

    translator = _translator(tmp_path, Empty())
    result = await translator.translate([ZH_SKILL])

    assert result == [ZH_SKILL]
    assert not (tmp_path / "translations").exists()


@pytest.mark.asyncio
async def test_rejects_non_list_and_oversized_requests(tmp_path):
    translator = _translator(tmp_path, _Recorder())

    with pytest.raises(ValueError):
        await translator.translate(ZH_SKILL)
    with pytest.raises(ValueError):
        await translator.translate([1, 2])
    with pytest.raises(ValueError):
        await translator.translate([ZH_SKILL] * 500)


def test_cache_key_ignores_whitespace_drift():
    assert cache_key("\u8702\u7fa4  \u6280\u80fd\n\u4e13\u5bb6", "en") == cache_key(
        "\u8702\u7fa4 \u6280\u80fd \u4e13\u5bb6", "en"
    )
    assert cache_key(ZH_SKILL, "en") != cache_key(ZH_SKILL, "zh")


@pytest.mark.asyncio
async def test_default_completer_requires_a_configured_model(tmp_path, monkeypatch):
    import jiuwenswarm.common.config as config_module

    monkeypatch.setattr(config_module, "get_default_models", lambda *a, **k: [])
    translator = MarketplaceTranslator(cache_dir=tmp_path / "translations")

    with pytest.raises(TranslationError):
        await translator.translate([ZH_SKILL])


@pytest.mark.asyncio
async def test_dedicated_translator_model_alias_selects_that_entry(tmp_path, monkeypatch):
    import jiuwenswarm.common.config as config_module

    entries = [
        {"alias": "chat-model", "model_client_config": {"api_base": "http://chat", "model_name": "chat"}},
        {"alias": "glm-5.3-flash", "model_client_config": {"api_base": "http://tr", "model_name": "glm-5.3-flash"}},
    ]
    monkeypatch.setattr(config_module, "get_default_models", lambda *a, **k: entries)
    translator = MarketplaceTranslator(
        cache_dir=tmp_path / "translations", model_alias="glm-5.3-flash"
    )

    resolved = translator._resolve_model()

    assert resolved["api_base"] == "http://tr"
    assert resolved["model_name"] == "glm-5.3-flash"


@pytest.mark.asyncio
async def test_unknown_translator_model_alias_is_rejected(tmp_path, monkeypatch):
    import jiuwenswarm.common.config as config_module

    entries = [
        {"alias": "chat-model", "model_client_config": {"api_base": "http://chat", "model_name": "chat"}},
    ]
    monkeypatch.setattr(config_module, "get_default_models", lambda *a, **k: entries)
    translator = MarketplaceTranslator(cache_dir=tmp_path / "translations", model_alias="does-not-exist")

    with pytest.raises(TranslationError, match="does-not-exist"):
        translator._resolve_model()


@pytest.mark.asyncio
async def test_cache_file_records_source_and_target(tmp_path):
    translator = _translator(tmp_path, _Recorder())
    await translator.translate([ZH_SKILL])

    cached = list((tmp_path / "translations").glob("*.json"))
    assert len(cached) == 1
    payload = json.loads(cached[0].read_text(encoding="utf-8"))
    assert payload == {
        "source": ZH_SKILL,
        "target": "en",
        "translation": f"EN({ZH_SKILL})",
    }


# --------------------------------------------------------------- repeat caching
@pytest.mark.asyncio
async def test_repeat_request_is_served_from_memory(tmp_path):
    """A second request must not re-read disk or call the model again."""
    recorder = _Recorder()
    translator = _translator(tmp_path, recorder)
    await translator.translate([ZH_ONE])

    for path in (tmp_path / "translations").glob("*.json"):
        path.unlink()

    again = await translator.translate([ZH_ONE])

    assert again == [f"EN({ZH_ONE})"]
    assert recorder.batches == [[ZH_ONE]]


@pytest.mark.asyncio
async def test_memo_is_scoped_to_one_cache_directory(tmp_path):
    """Separate caches must not leak translations into each other."""
    first = _Recorder()
    second = _Recorder()
    await _translator(tmp_path / "a", first).translate([ZH_TEAM])
    await _translator(tmp_path / "b", second).translate([ZH_TEAM])

    assert first.batches == [[ZH_TEAM]]
    assert second.batches == [[ZH_TEAM]]


@pytest.mark.asyncio
async def test_concurrent_requests_share_one_model_call(tmp_path):
    """Skills and Experts toolbars ask for the same strings at the same time."""
    import asyncio

    class Slow:
        def __init__(self):
            self.batches: list[list[str]] = []

        async def __call__(self, texts, target):
            self.batches.append(list(texts))
            await asyncio.sleep(0.05)
            return [f"EN({text})" for text in texts]

    recorder = Slow()
    texts = [ZH_ONE, ZH_SKILL]
    left, right = await asyncio.gather(
        _translator(tmp_path, recorder).translate(texts),
        _translator(tmp_path, recorder).translate(texts),
    )

    assert left == right == [f"EN({text})" for text in texts]
    assert len(recorder.batches) == 1, "the second request must join the first"


@pytest.mark.asyncio
async def test_failed_batch_does_not_strand_a_waiter(tmp_path):
    import asyncio

    from jiuwenswarm.server.runtime.marketplace import translation as translation_module

    class Failing:
        async def __call__(self, texts, target):
            await asyncio.sleep(0.02)
            raise TranslationError("provider down")

    owner = _translator(tmp_path, Failing())
    waiter = _translator(tmp_path, Failing())

    results = await asyncio.wait_for(
        asyncio.gather(owner.translate([ZH_SKILL]), waiter.translate([ZH_SKILL])),
        timeout=5,
    )

    assert results == [[ZH_SKILL], [ZH_SKILL]]
    assert translation_module._INFLIGHT == {}
    assert translation_module._MEMO.get((str(tmp_path / "translations"), cache_key(ZH_SKILL, "en"))) is None


# ------------------------------------------------------------------ 429 handling
def test_call_interval_can_be_configured(monkeypatch):
    from jiuwenswarm.server.runtime.marketplace import translation as translation_module

    monkeypatch.setenv("JIUWENSWARM_TRANSLATE_INTERVAL", "0")
    assert translation_module._call_interval() == 0.0

    monkeypatch.setenv("JIUWENSWARM_TRANSLATE_INTERVAL", "1.5")
    assert translation_module._call_interval() == 1.5

    monkeypatch.setenv("JIUWENSWARM_TRANSLATE_INTERVAL", "not-a-number")
    assert translation_module._call_interval() == translation_module._MIN_CALL_INTERVAL_SECONDS


def test_retry_delay_prefers_the_retry_after_header():
    from jiuwenswarm.server.runtime.marketplace import translation as translation_module

    class Response:
        headers = {"retry-after": "7"}

    with_header = Exception("429")
    with_header.response = Response()  # type: ignore[attr-defined]

    assert translation_module._retry_delay(with_header, 0) == 7.0
    assert translation_module._retry_delay(Exception("429"), 0) == translation_module._BACKOFF_SECONDS[0]


@pytest.mark.asyncio
async def test_calls_are_spaced_out(monkeypatch):
    import asyncio

    from jiuwenswarm.server.runtime.marketplace import translation as translation_module

    monkeypatch.setenv("JIUWENSWARM_TRANSLATE_INTERVAL", "0.12")
    translation_module._SLOT_BY_LOOP.clear()
    loop = asyncio.get_running_loop()

    started = loop.time()
    for _ in range(3):
        await translation_module._pace_call()

    assert loop.time() - started >= 0.2


@pytest.mark.asyncio
async def test_rate_limit_is_waited_out_then_succeeds(tmp_path, monkeypatch):
    """A 429 must be absorbed by the retry, not surfaced as a failure."""
    import asyncio
    import json
    from types import SimpleNamespace

    import httpx
    import openai

    from jiuwenswarm.server.runtime.marketplace import translation as translation_module

    monkeypatch.setenv("JIUWENSWARM_TRANSLATE_INTERVAL", "0")

    class Completions:
        def __init__(self) -> None:
            self.attempts = 0

        async def create(self, **kwargs):
            self.attempts += 1
            if self.attempts == 1:
                raise openai.RateLimitError(
                    "429",
                    response=httpx.Response(
                        429,
                        headers={"retry-after": "0"},
                        request=httpx.Request("POST", "http://x/v1/chat/completions"),
                    ),
                    body=None,
                )
            payload = json.dumps([f"EN({text})" for text in json.loads(kwargs["messages"][1]["content"])])
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
            )

    completions = Completions()
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions),
    )
    translator = MarketplaceTranslator(
        cache_dir=tmp_path / "translations",
        model_client_config={"api_base": "http://x", "api_key": "k", "model_name": "m"},
    )

    translated = await asyncio.wait_for(
        translator._request(client, openai, [ZH_SKILL], "en"), timeout=5
    )

    assert completions.attempts == 2
    assert json.loads(translated.choices[0].message.content) == [f"EN({ZH_SKILL})"]
    assert translation_module._MAX_CALL_ATTEMPTS == 3


@pytest.mark.asyncio
async def test_untranslated_counts_strings_the_model_dropped(tmp_path):
    """The client needs to know a batch was only partly served."""

    class Exhausted:
        """Quota is gone for the whole call, halves included."""

        async def __call__(self, texts, target):
            raise TranslationError("rate limited")

    translator = _translator(tmp_path, Exhausted())

    result = await translator.translate([ZH_SKILL, ZH_TEAM])

    assert result == [ZH_SKILL, ZH_TEAM], "source text is returned unchanged"
    assert translator.untranslated == 2


@pytest.mark.asyncio
async def test_complete_batch_reports_nothing_untranslated(tmp_path):
    translator = _translator(tmp_path, _Recorder())

    await translator.translate([ZH_SKILL])

    assert translator.untranslated == 0
