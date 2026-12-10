# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""On-demand translation of marketplace metadata.

The SkillHub catalog is authored in mixed Chinese/English. Display strings such
as ``display_name`` and ``short_desc`` are frequently Chinese while identifiers
(``name``, ``asset_id``) stay ASCII, so translation happens on the display
layer only, keyed by content hash, and is cached on disk. A string is paid for
once even across restarts.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_TARGET = "en"
MAX_ITEMS = 400
MAX_ITEM_CHARS = 6000
CHUNK_ITEMS = 20
CHUNK_CHARS = 12000

# CJK unified ideographs plus extensions and compatibility blocks. Punctuation
# ranges are excluded so that purely typographic strings stay untouched.
_CJK_PATTERN = re.compile(
    "[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ffff]"
)

_SYSTEM_PROMPT = (
    "You are a translation engine for software catalog metadata. "
    "Translate every input string into {target}. Rules: "
    "keep product names, package identifiers, version strings, URLs, file paths, "
    "CLI commands and code snippets unchanged; preserve inline code and markdown; "
    "keep the meaning concise and do not add commentary. "
    "Return ONLY a JSON array of strings with exactly {count} elements, in the "
    "same order as the input. Do not wrap the array in an object."
)


class TranslationError(RuntimeError):
    """Raised when translation cannot be attempted for a batch."""


def has_cjk(text: str) -> bool:
    """Return True when the text contains characters needing translation."""
    return bool(text) and bool(_CJK_PATTERN.search(text))


def _cache_root() -> Path:
    data_dir = os.environ.get("JIUWENSWARM_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir).expanduser() / "cache" / "translations"
    try:
        from jiuwenswarm.common.utils import get_config_dir

        return Path(get_config_dir()).parent / "cache" / "translations"
    except Exception:  # pragma: no cover - minimal installs
        return Path.home() / ".jiuwenswarm" / "cache" / "translations"


def cache_key(text: str, target: str) -> str:
    """Stable cache key; whitespace-normalised so formatting drift still hits."""
    normalised = " ".join(text.split())
    digest = hashlib.sha256(f"{target}\x00{normalised}".encode("utf-8")).hexdigest()
    return digest


def _strip_fences(content: str) -> str:
    stripped = content.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _parse_translation_array(content: str, expected: int) -> list[str] | None:
    payload = _strip_fences(content)
    try:
        parsed = json.loads(payload)
    except (json.JSONDecodeError, TypeError):
        start, end = payload.find("["), payload.rfind("]")
        if start < 0 or end <= start:
            return None
        try:
            parsed = json.loads(payload[start : end + 1])
        except (json.JSONDecodeError, TypeError):
            return None
    if not isinstance(parsed, list) or len(parsed) != expected:
        return None
    if not all(isinstance(item, str) for item in parsed):
        return None
    return [item.strip() or None for item in parsed]  # type: ignore[list-item]


class MarketplaceTranslator:
    """Translate marketplace display strings into a target language.

    ``completer`` lets callers (and tests) supply the model bridge. It receives
    one chunk of strings and must return the same number of translations.
    """

    def __init__(
        self,
        *,
        cache_dir: Path | None = None,
        model_client_config: dict[str, Any] | None = None,
        completer: Callable[[list[str], str], Awaitable[list[str]]] | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._cache_dir = Path(cache_dir) if cache_dir else _cache_root()
        self._model_config = model_client_config
        self._completer = completer
        self._timeout = timeout
        self._resolved_model: dict[str, str] | None = None

    # ------------------------------------------------------------------ model
    def _resolve_model(self) -> dict[str, str]:
        if self._resolved_model is not None:
            return self._resolved_model
        if self._model_config is not None:
            config = self._model_config
        else:
            from jiuwenswarm.common.config import get_default_models

            entries = get_default_models() or []
            if not entries:
                raise TranslationError("no model is configured")
            config = (entries[0] or {}).get("model_client_config") or {}
        api_base = str(config.get("api_base") or "").strip()
        api_key = str(config.get("api_key") or "").strip()
        model_name = str(config.get("model_name") or "").strip()
        if not api_base or not model_name:
            raise TranslationError("no model is configured")
        self._resolved_model = {
            "api_base": api_base,
            "api_key": api_key,
            "model_name": model_name,
        }
        return self._resolved_model

    async def _call_model(self, texts: list[str], target: str) -> list[str]:
        """Ask the configured model for one batch of translations."""
        if self._completer is not None:
            return await self._completer(texts, target)
        config = self._resolve_model()
        try:
            import openai
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise TranslationError("openai client is unavailable") from exc
        client = openai.AsyncOpenAI(
            api_key=config["api_key"] or "EMPTY",
            base_url=config["api_base"],
            timeout=self._timeout,
            max_retries=1,
        )
        try:
            completion = await client.chat.completions.create(
                model=config["model_name"],
                temperature=0,
                messages=[
                    {
                        "role": "system",
                        "content": _SYSTEM_PROMPT.format(
                            target=target, count=len(texts)
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps(texts, ensure_ascii=False),
                    },
                ],
            )
        finally:
            close = getattr(client, "close", None)
            if close is not None:
                try:
                    await close()
                except Exception:  # pragma: no cover - best effort
                    pass
        content = ""
        if completion.choices:
            content = completion.choices[0].message.content or ""
        parsed = _parse_translation_array(content, len(texts))
        if parsed is None:
            raise TranslationError("model returned an unusable translation payload")
        return [item if isinstance(item, str) else texts[i] for i, item in enumerate(parsed)]

    # ------------------------------------------------------------------ cache
    def _cache_file(self, key: str) -> Path:
        return self._cache_dir / f"{key}.json"

    def _read_cache(self, key: str) -> str | None:
        try:
            payload = json.loads(self._cache_file(key).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        value = payload.get("translation")
        return value if isinstance(value, str) else None

    def _write_cache(self, key: str, source: str, target: str, translation: str) -> None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_file(key)
            temp = path.with_suffix(".tmp")
            temp.write_text(
                json.dumps(
                    {"source": source, "target": target, "translation": translation},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            temp.replace(path)
        except OSError:  # pragma: no cover - read-only data directory
            logger.debug("[translate] cache write failed", exc_info=True)

    # ----------------------------------------------------------------- public
    @staticmethod
    def _validate(texts: Any) -> list[str]:
        if not isinstance(texts, list):
            raise ValueError("texts must be a list of strings")
        if len(texts) > MAX_ITEMS:
            raise ValueError(f"too many items (max {MAX_ITEMS})")
        result: list[str] = []
        for item in texts:
            if not isinstance(item, str):
                raise ValueError("texts must be a list of strings")
            result.append(item[:MAX_ITEM_CHARS])
        return result

    async def translate(
        self, texts: list[str], *, target: str = DEFAULT_TARGET
    ) -> list[str]:
        """Return translations for ``texts``, preserving order and length.

        Strings without CJK characters, and strings whose translation is not
        available, are returned unchanged so the caller can render safely.
        """
        items = self._validate(texts)
        result: list[str] = list(items)

        pending: dict[str, list[int]] = {}
        for index, text in enumerate(items):
            key = cache_key(text, target) if has_cjk(text) else ""
            if not key:
                continue
            cached = self._read_cache(key)
            if cached is not None:
                result[index] = cached
            else:
                pending.setdefault(key, []).append(index)

        if not pending:
            return result

        # One request per distinct source string, then fan the answer back out.
        keys = list(pending)
        sources = [items[pending[key][0]] for key in keys]
        if self._completer is None:
            # Fail fast so the UI can disable the control instead of silently
            # returning untranslated text batch by batch.
            self._resolve_model()
        for chunk_keys, chunk_sources in self._chunks(keys, sources):
            try:
                translated = await self._call_model(chunk_sources, target)
            except (TranslationError, asyncio.TimeoutError):
                logger.info("[translate] batch failed; keeping source text")
                continue
            except Exception:  # pragma: no cover - provider failure
                logger.warning("[translate] provider error", exc_info=True)
                continue
            if not isinstance(translated, list) or len(translated) != len(chunk_sources):
                logger.info("[translate] batch returned the wrong shape; keeping source text")
                continue
            for key, source, value in zip(chunk_keys, chunk_sources, translated):
                if not isinstance(value, str) or not value.strip():
                    continue
                for index in pending[key]:
                    result[index] = value
                self._write_cache(key, source, target, value)
        return result

    @staticmethod
    def _chunks(
        keys: list[str], sources: list[str]
    ) -> list[tuple[list[str], list[str]]]:
        chunks: list[tuple[list[str], list[str]]] = []
        batch_keys: list[str] = []
        batch_sources: list[str] = []
        size = 0
        for key, source in zip(keys, sources):
            if batch_sources and (
                len(batch_sources) >= CHUNK_ITEMS or size + len(source) > CHUNK_CHARS
            ):
                chunks.append((batch_keys, batch_sources))
                batch_keys, batch_sources, size = [], [], 0
            batch_keys.append(key)
            batch_sources.append(source)
            size += len(source)
        if batch_sources:
            chunks.append((batch_keys, batch_sources))
        return chunks
