# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
"""Unit tests for the remote (custom base URL) model catalog fetch."""

import httpx
import pytest

from jiuwenswarm.common.config_panel.remote_model_catalog import (
    MAX_REMOTE_MODEL_IDS,
    RemoteModelsError,
    fetch_remote_models_sync,
    normalize_remote_models_base,
    parse_remote_model_ids,
)


def test_normalize_rejects_non_http_bases():
    with pytest.raises(RemoteModelsError) as bad_scheme:
        normalize_remote_models_base("ftp://example.internal")
    assert bad_scheme.value.code == "INVALID_BASE_URL"
    with pytest.raises(RemoteModelsError):
        normalize_remote_models_base("not a url")
    with pytest.raises(RemoteModelsError):
        normalize_remote_models_base("")
    assert normalize_remote_models_base(" https://api.example.com/v1/ ") == "https://api.example.com/v1"


def test_parse_accepts_standard_data_list_and_dedupes_in_server_order():
    payload = {
        "object": "list",
        "data": [
            {"id": "glm-5.2", "object": "model"},
            {"id": " qwen3.8 "},
            {"id": "glm-5.2"},
            "plain-model-id",
            {"name": "named-model"},
            {"object": "model"},
            None,
        ],
    }
    assert parse_remote_model_ids(payload) == [
        "glm-5.2",
        "qwen3.8",
        "plain-model-id",
        "named-model",
    ]


def test_parse_accepts_models_root_and_bare_list_shapes():
    assert parse_remote_model_ids({"models": [{"model": "m1"}, {"slug": "m2"}]}) == ["m1", "m2"]
    assert parse_remote_model_ids(["a", "b", "a"]) == ["a", "b"]


def test_parse_rejects_unusable_bodies_and_oversized_catalogs():
    for payload in (None, 42, "list", {"data": "not-a-list"}, {"models": {"a": 1}}):
        with pytest.raises(RemoteModelsError) as invalid:
            parse_remote_model_ids(payload)
        assert invalid.value.code == "INVALID_RESPONSE"
    with pytest.raises(RemoteModelsError) as empty:
        parse_remote_model_ids({"data": [{}, "", {"id": "  "}]})
    assert empty.value.code == "EMPTY_CATALOG"
    with pytest.raises(RemoteModelsError) as too_many:
        parse_remote_model_ids({"data": [{"id": f"m{index}"} for index in range(MAX_REMOTE_MODEL_IDS + 1)]})
    assert too_many.value.code == "TOO_MANY_MODELS"


def test_fetch_requires_https_or_http_base_without_calling_the_network():
    with pytest.raises(RemoteModelsError) as invalid:
        fetch_remote_models_sync("example.com/v1", "sk-test")
    assert invalid.value.code == "INVALID_BASE_URL"


def _install_transport(monkeypatch, handler):
    def fake_get(url, headers=None, timeout=None):
        request = httpx.Request("GET", url, headers=headers or {})
        return handler(request)

    monkeypatch.setattr(httpx, "get", fake_get)


def test_fetch_lists_every_remote_model_with_bearer_key(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"data": [{"id": "m-a"}, {"id": "m-b"}]})

    _install_transport(monkeypatch, handler)
    assert fetch_remote_models_sync("https://gw.example/v1/", "sk-secret") == ["m-a", "m-b"]
    assert seen["url"] == "https://gw.example/v1/models"
    assert seen["authorization"] == "Bearer sk-secret"


def test_fetch_retries_versioned_path_when_plain_models_is_404(monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(404, json={"error": "no route"})
        return httpx.Response(200, json={"data": [{"id": "m-1"}]})

    _install_transport(monkeypatch, handler)
    assert fetch_remote_models_sync("https://gw.example", "") == ["m-1"]
    assert calls == ["https://gw.example/models", "https://gw.example/v1/models"]


def test_fetch_maps_auth_rate_limit_and_http_failures(monkeypatch):
    for status, code in ((401, "AUTH_FAILED"), (403, "AUTH_FAILED"), (429, "RATE_LIMITED"), (500, "HTTP_ERROR")):
        _install_transport(monkeypatch, lambda request, status=status: httpx.Response(status, json={}))
        with pytest.raises(RemoteModelsError) as failure:
            fetch_remote_models_sync("https://gw.example/v1", "sk-test")
        assert failure.value.code == code
        assert "sk-test" not in failure.value.message
        assert "gw.example" not in failure.value.message


def test_fetch_reports_network_and_non_json_failures(monkeypatch):
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    _install_transport(monkeypatch, unreachable)
    with pytest.raises(RemoteModelsError) as network:
        fetch_remote_models_sync("https://gw.example/v1", "sk-test")
    assert network.value.code == "NETWORK_ERROR"

    _install_transport(monkeypatch, lambda request: httpx.Response(200, text="<html/>"))
    with pytest.raises(RemoteModelsError) as invalid:
        fetch_remote_models_sync("https://gw.example/v1", "sk-test")
    assert invalid.value.code == "INVALID_RESPONSE"


def test_fetch_open_endpoint_omits_authorization_header(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"data": [{"id": "m"}]})

    _install_transport(monkeypatch, handler)
    assert fetch_remote_models_sync("https://gw.example/v1", "   ") == ["m"]
    assert seen["authorization"] is None
