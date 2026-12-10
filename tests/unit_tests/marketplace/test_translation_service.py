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
            return ["only-one"]

    translator = _translator(tmp_path, Broken())

    result = await translator.translate([ZH_SKILL, ZH_TEAM])

    assert result == [ZH_SKILL, ZH_TEAM]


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
