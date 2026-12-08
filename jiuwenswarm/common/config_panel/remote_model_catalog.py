# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
"""Fetch the model catalog of an OpenAI-compatible base URL plus API key.

Backs the Web "install all models" flow: the user provides a custom
endpoint and credential, and the page lists every model the endpoint
exposes so each can be added as a custom OpenAI model. Only transport
and parsing live here; persistence stays with ``models.upsert``.
"""

from __future__ import annotations

from typing import Any

REMOTE_MODELS_TIMEOUT_SECONDS = 15.0
REMOTE_MODELS_FALLBACK_TIMEOUT_SECONDS = 20.0
MAX_REMOTE_MODEL_IDS = 500

_ID_KEYS = ("id", "name", "model", "slug")


class RemoteModelsError(Exception):
    """A fetch failure whose message never echoes credentials."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_remote_models_base(api_base: object) -> str:
    """Return a usable http(s) base URL, or raise ``RemoteModelsError``.

    Args:
        api_base: The endpoint root as typed by the user, with or without
            a trailing ``/v1`` (and with or without a trailing slash).

    Returns:
        The trimmed base URL without a trailing slash.

    Raises:
        RemoteModelsError: The value is not an http(s) URL.
    """
    base = str(api_base or "").strip().rstrip("/")
    if not base.lower().startswith(("http://", "https://")):
        raise RemoteModelsError("INVALID_BASE_URL", "the base URL must start with http:// or https://")
    if len(base) > 512:
        raise RemoteModelsError("INVALID_BASE_URL", "the base URL is too long")
    return base


def _candidate_endpoints(base: str) -> list[str]:
    """Ordered ``/models`` URLs to try for one base URL.

    OpenAI-compatible deployments differ on whether the published base
    URL already contains ``/v1``. The plain ``<base>/models`` request
    comes first; a 404 falls back to ``<base>/v1/models`` so a
    root-published address still resolves without the user retyping it.
    """
    candidates = [f"{base}/models"]
    if not base.endswith("/v1"):
        candidates.append(f"{base}/v1/models")
    return candidates


def _model_id_from_entry(entry: Any) -> str:
    if isinstance(entry, str):
        return entry.strip()
    if not isinstance(entry, dict):
        return ""
    for key in _ID_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def parse_remote_model_ids(payload: Any) -> list[str]:
    """Extract unique model IDs from an OpenAI-compatible catalog body.

    Accepts the standard ``{"data": [...]}`` shape plus gateways that
    answer with a bare ``{"models": [...]}`` list. Entries may be plain
    strings or objects with an identifier under ``id``/``name``/``model``/
    ``slug``. Server order is preserved so provider-preferred ordering
    survives the round trip.

    Raises:
        RemoteModelsError: The body has no usable catalog list, exceeds
            ``MAX_REMOTE_MODEL_IDS`` entries, or names no model.
    """
    entries: Any = None
    if isinstance(payload, dict):
        for key in ("data", "models"):
            value = payload.get(key)
            if isinstance(value, list):
                entries = value
                break
    elif isinstance(payload, list):
        entries = payload
    if not isinstance(entries, list):
        raise RemoteModelsError("INVALID_RESPONSE", "the endpoint returned an unexpected catalog body")
    if len(entries) > MAX_REMOTE_MODEL_IDS:
        raise RemoteModelsError(
            "TOO_MANY_MODELS",
            f"the endpoint exposes more than {MAX_REMOTE_MODEL_IDS} models",
        )
    ids: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        model_id = _model_id_from_entry(entry)
        if model_id and model_id not in seen:
            seen.add(model_id)
            ids.append(model_id)
    if not ids:
        raise RemoteModelsError("EMPTY_CATALOG", "the endpoint returned no usable models")
    return ids


def _fetch_json_sync(endpoint: str, headers: dict[str, str], timeout: float) -> tuple[Any, int | None]:
    """GET one ``/models`` URL and return ``(json, status)``.

    Network failures surface as ``(None, None)``; a status code is
    always returned for HTTP responses so the caller can distinguish
    auth problems from routing misses.
    """
    import httpx  # noqa: PLC0415 - loaded lazily like the other panel probes

    try:
        response = httpx.get(endpoint, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - report the failure class, not the URL
        raise RemoteModelsError(
            "NETWORK_ERROR", f"the endpoint could not be reached ({type(exc).__name__})"
        ) from exc
    if response.status_code != 200:
        return None, response.status_code
    try:
        return response.json(), 200
    except ValueError as exc:
        raise RemoteModelsError("INVALID_RESPONSE", "the endpoint returned a non-JSON body") from exc


def fetch_remote_models_sync(api_base: object, api_key: object) -> list[str]:
    """Fetch every model ID a custom OpenAI-compatible endpoint exposes.

    Args:
        api_base: The endpoint root as typed by the user.
        api_key: The bearer credential; optional for open endpoints.

    Returns:
        Unique model IDs in server order, capped at ``MAX_REMOTE_MODEL_IDS``.

    Raises:
        RemoteModelsError: Bad base URL, network failure, auth failure
            (HTTP 401/403), rate limiting (HTTP 429), non-JSON body, or
            an empty/unparseable catalog. Messages never contain the
            credential or the endpoint URL.
    """
    base = normalize_remote_models_base(api_base)
    headers = {"Accept": "application/json"}
    key = str(api_key or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    candidates = _candidate_endpoints(base)
    status: int | None = None
    last_index = len(candidates) - 1
    for index, endpoint in enumerate(candidates):
        payload, status = _fetch_json_sync(
            endpoint,
            headers,
            REMOTE_MODELS_TIMEOUT_SECONDS if index == 0 else REMOTE_MODELS_FALLBACK_TIMEOUT_SECONDS,
        )
        if payload is None and status == 404 and index < last_index:
            # Root-published base without /v1: try the versioned path once.
            continue
        if payload is None and status is not None:
            if status in (401, 403):
                raise RemoteModelsError(
                    "AUTH_FAILED", f"authentication failed (HTTP {status}); check the API key"
                )
            if status == 429:
                raise RemoteModelsError("RATE_LIMITED", f"rate limited (HTTP {status}); retry later")
            raise RemoteModelsError(
                "HTTP_ERROR", f"the endpoint returned HTTP {status}"
            )
        return parse_remote_model_ids(payload)
    raise RemoteModelsError("HTTP_ERROR", f"the endpoint returned HTTP {status}")
