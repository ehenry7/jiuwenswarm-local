# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""On-demand translation of marketplace metadata.

The SkillHub catalog is authored in mixed Chinese/English. Display strings such
as ``display_name`` and ``short_desc`` are frequently Chinese while identifiers
(``name``, ``asset_id``) stay ASCII, so translation happens on the display
layer only, keyed by content hash, and cached in three tiers: an in-memory
memo, an in-flight registry that coalesces concurrent requests for the same
string, and one JSON file per string on disk. A string is paid for once, per
process and across restarts.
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
# Bigger batches mean fewer model calls, and the shared endpoint allows only ~30
# requests per minute. A malformed oversized answer is recovered by halving the
# batch instead of dropping every string in it.
CHUNK_ITEMS = 60
CHUNK_CHARS = 16000

# Translation shares the chat quota, so calls are spaced out and rate limits are
# waited out instead of being surfaced as a failure.
_MIN_CALL_INTERVAL_SECONDS = 2.5
_MAX_CALL_ATTEMPTS = 3
_BACKOFF_SECONDS = (4.0, 10.0)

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


# --------------------------------------------------------------- shared state
# A translator instance is created per RPC, so both layers below live at module
# level: they are shared by every request handled by this AgentServer process.
#
# ``_MEMO`` keeps the hot working set in memory so a repeat request never reads
# a JSON file per string. ``_INFLIGHT`` coalesces concurrent requests for the
# same string - the marketplace mounts several toolbars at once, and without it
# each of them would pay for an identical model round-trip.
_MEMO_LIMIT = 8192
_MEMO: dict[tuple[str, str], str] = {}
_INFLIGHT: dict[tuple[str, str], asyncio.Future] = {}


def _settle(future: asyncio.Future, value: str | None) -> None:
    """Resolve ``future`` once; later callers keep the first answer."""
    if not future.done():
        future.set_result(value)


def clear_translation_cache() -> None:
    """Drop the in-process memo (diagnostics and tests)."""
    _MEMO.clear()


# ------------------------------------------------------------------ throttling
# One slot per call site: each caller reserves the next start time and sleeps
# until then, so translation never bursts into the endpoint's per-minute limit.
_SLOT_BY_LOOP: dict[int, float] = {}


def _call_interval() -> float:
    raw = os.environ.get("JIUWENSWARM_TRANSLATE_INTERVAL", "").strip()
    if not raw:
        return _MIN_CALL_INTERVAL_SECONDS
    try:
        return max(0.0, float(raw))
    except ValueError:
        return _MIN_CALL_INTERVAL_SECONDS


def _retry_delay(exc: Exception, attempt: int) -> float:
    """Honour ``Retry-After`` when the endpoint sends one, else back off."""
    response = getattr(exc, "response", None)
    header = None
    if response is not None:
        try:
            header = response.headers.get("retry-after")
        except Exception:  # pragma: no cover - defensive
            header = None
    if header:
        try:
            return max(0.0, float(header))
        except (TypeError, ValueError):
            return _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]
    return _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]


async def _pace_call() -> None:
    """Wait until this process's next translation call is due."""
    interval = _call_interval()
    if interval <= 0:
        return
    loop = asyncio.get_running_loop()
    key = id(loop)
    now = loop.time()
    wait = interval - (now - _SLOT_BY_LOOP.get(key, 0.0))
    # Reserve the slot before awaiting, so concurrent callers queue up.
    _SLOT_BY_LOOP[key] = now + max(0.0, wait)
    if wait > 0:
        await asyncio.sleep(wait)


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
        model_alias: str | None = None,
    ) -> None:
        self._cache_dir = Path(cache_dir) if cache_dir else _cache_root()
        self._model_config = model_client_config
        self._completer = completer
        self._timeout = timeout
        self._model_alias = str(model_alias or "").strip()
        self._resolved_model: dict[str, str] | None = None
        # Distinct strings the last ``translate`` call could not translate.
        # The handler builds one instance per request, so reading this after the
        # call is safe and lets the UI distinguish "partly stalled, retry" from
        # "nothing to translate".
        self.untranslated = 0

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
            config = None
            if self._model_alias:
                for entry in entries:
                    if str((entry or {}).get("alias") or "").strip() == self._model_alias:
                        config = (entry or {}).get("model_client_config") or {}
                        break
                if config is None:
                    raise TranslationError(
                        f"translator model '{self._model_alias}' is not a configured model alias"
                    )
            if config is None:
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
            # Retries are handled here so the backoff is visible and bounded;
            # the SDK's own retries would silently consume quota.
            max_retries=0,
        )
        try:
            completion = await self._request(client, openai, texts, target)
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

    async def _request(self, client, openai, texts: list[str], target: str):
        """One paced request, waiting out a rate limit instead of failing."""
        last_error: Exception | None = None
        for attempt in range(_MAX_CALL_ATTEMPTS):
            await _pace_call()
            try:
                return await client.chat.completions.create(
                    model=self._resolve_model()["model_name"],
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
            except openai.RateLimitError as exc:
                last_error = exc
                if attempt == _MAX_CALL_ATTEMPTS - 1:
                    break
                delay = _retry_delay(exc, attempt)
                logger.info(
                    "[translate] rate limited; retrying in %.1fs (%d/%d)",
                    delay,
                    attempt + 1,
                    _MAX_CALL_ATTEMPTS,
                )
                await asyncio.sleep(delay)
        assert last_error is not None  # loop always sets it before breaking
        raise last_error

    # ------------------------------------------------------------------ cache
    def _cache_file(self, key: str) -> Path:
        return self._cache_dir / f"{key}.json"

    def _memo_key(self, key: str) -> tuple[str, str]:
        return (str(self._cache_dir), key)

    def _lookup(self, key: str) -> str | None:
        """Return a known translation from memory, then from disk."""
        memo_key = self._memo_key(key)
        cached = _MEMO.get(memo_key)
        if cached is not None:
            return cached
        cached = self._read_cache(key)
        if cached is not None:
            self._remember(memo_key, cached)
        return cached

    @staticmethod
    def _remember(memo_key: tuple[str, str], translation: str) -> None:
        if len(_MEMO) >= _MEMO_LIMIT:
            # Oldest-first eviction; the disk cache remains the durable layer.
            _MEMO.pop(next(iter(_MEMO)), None)
        _MEMO[memo_key] = translation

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
        # Keep the in-memory layer in step even when the disk is read-only.
        self._remember(self._memo_key(key), translation)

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
        self.untranslated = 0
        filled: set[str] = set()

        pending: dict[str, list[int]] = {}
        joined: dict[str, tuple[asyncio.Future, list[int]]] = {}
        for index, text in enumerate(items):
            key = cache_key(text, target) if has_cjk(text) else ""
            if not key:
                continue
            cached = self._lookup(key)
            if cached is not None:
                result[index] = cached
                continue
            in_flight = _INFLIGHT.get(self._memo_key(key))
            if in_flight is not None:
                # Another request is already paying for this exact string.
                _, indexes = joined.setdefault(key, (in_flight, []))
                indexes.append(index)
                continue
            pending.setdefault(key, []).append(index)

        # Claim every string this request owns before the first await, so a
        # concurrent request cannot start a second batch for the same text.
        futures: dict[str, asyncio.Future] = {}
        if pending:
            loop = asyncio.get_running_loop()
            for key in pending:
                future: asyncio.Future = loop.create_future()
                futures[key] = future
                _INFLIGHT[self._memo_key(key)] = future
        try:
            if joined:
                owners = list(joined)
                answers = await asyncio.gather(
                    *(joined[key][0] for key in owners), return_exceptions=True
                )
                for key, answer in zip(owners, answers):
                    if not isinstance(answer, str) or not answer.strip():
                        continue
                    self._remember(self._memo_key(key), answer)
                    filled.add(key)
                    for index in joined[key][1]:
                        result[index] = answer

            if pending:
                # One model call per distinct source string, then fan the
                # answer back out to every position that needed it.
                keys = list(pending)
                sources = [items[pending[key][0]] for key in keys]
                if self._completer is None:
                    # Fail fast so the UI can disable the control instead of
                    # silently returning untranslated text batch by batch.
                    self._resolve_model()
                for chunk_keys, chunk_sources in self._chunks(keys, sources):
                    translated = await self._translate_sources(chunk_sources, target)
                    for key, source, value in zip(chunk_keys, chunk_sources, translated):
                        if not value:
                            continue
                        for index in pending[key]:
                            result[index] = value
                        self._write_cache(key, source, target, value)
                        filled.add(key)
                        _settle(futures[key], value)
        finally:
            # Waiters must never hang on a batch that failed or was cancelled.
            for key, future in futures.items():
                _settle(future, None)
                _INFLIGHT.pop(self._memo_key(key), None)
            self.untranslated = len(pending) - len(filled)
        return result

    async def _translate_sources(
        self, sources: list[str], target: str
    ) -> list[str | None]:
        """Translate one batch, halving it when the answer is unusable.

        A single malformed answer used to discard every string in the batch.
        Splitting keeps the good half and only re-asks for what really failed,
        so a long batch degrades gracefully instead of going untranslated.
        """
        try:
            translated = await self._call_model(sources, target)
        except (TranslationError, asyncio.TimeoutError):
            logger.info("[translate] batch failed; keeping source text")
            translated = None
        except Exception:  # pragma: no cover - provider failure
            logger.warning("[translate] provider error", exc_info=True)
            translated = None
        if isinstance(translated, list) and len(translated) == len(sources):
            return [
                value if isinstance(value, str) and value.strip() else None
                for value in translated
            ]
        if len(sources) == 1:
            logger.info("[translate] batch entry unusable; keeping source text")
            return [None]
        logger.info("[translate] unusable batch of %d; retrying in halves", len(sources))
        middle = len(sources) // 2
        left = await self._translate_sources(sources[:middle], target)
        right = await self._translate_sources(sources[middle:], target)
        return left + right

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
