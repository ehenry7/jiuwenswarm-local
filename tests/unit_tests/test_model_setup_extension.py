# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
"""Unit tests for the model-setup Web-channel plugin (models.remote_list)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from jiuwenswarm.extensions.model_setup.extension import ModelSetupApplicationPlugin


def make_channel():
    methods: dict[str, object] = {}
    channel = SimpleNamespace(
        register_method=lambda name, method, **kwargs: methods.update({name: method}),
        send_response=AsyncMock(),
    )
    return channel, methods


def bind_plugin():
    plugin = ModelSetupApplicationPlugin()
    channel, methods = make_channel()
    plugin.bind_web_channel(channel, SimpleNamespace())
    return methods, channel


@pytest.mark.asyncio
async def test_plugin_registers_local_remote_list_rpc():
    methods, _channel = bind_plugin()
    assert "models.remote_list" in methods


@pytest.mark.asyncio
async def test_remote_list_requires_object_params_and_api_base(monkeypatch):
    methods, channel = bind_plugin()
    handler = methods["models.remote_list"]

    called = False

    def fake_fetch(api_base, api_key):
        nonlocal called
        called = True
        return ["m"]

    monkeypatch.setattr(
        "jiuwenswarm.common.config_panel.remote_model_catalog.fetch_remote_models_sync", fake_fetch
    )
    await handler(None, "req", None, "session")
    assert not called
    assert channel.send_response.call_args.kwargs["code"] == "BAD_REQUEST"

    await handler(None, "req-2", {"api_key": "sk"}, "session")
    assert not called
    assert channel.send_response.call_args.kwargs["code"] == "BAD_REQUEST"

    await handler(None, "req-3", {"api_base": "https://gw.example/v1", "api_key": 5}, "session")
    assert not called
    assert channel.send_response.call_args.kwargs["code"] == "BAD_REQUEST"


@pytest.mark.asyncio
async def test_remote_list_returns_models_and_never_echoes_credentials(monkeypatch):
    methods, channel = bind_plugin()
    handler = methods["models.remote_list"]

    seen = {}

    def fake_fetch(api_base, api_key):
        seen["api_base"] = api_base
        seen["api_key"] = api_key
        return ["m-1", "m-2"]

    monkeypatch.setattr(
        "jiuwenswarm.common.config_panel.remote_model_catalog.fetch_remote_models_sync", fake_fetch
    )
    await handler(channel, "req", {"api_base": " https://gw.example/v1 ", "api_key": "sk-secret"}, "session")
    kwargs = channel.send_response.call_args.kwargs
    assert kwargs["ok"] is True
    assert kwargs["payload"] == {"models": ["m-1", "m-2"], "source": "remote"}
    assert seen["api_key"] == "sk-secret"
    assert "sk-secret" not in str(kwargs)


@pytest.mark.asyncio
async def test_remote_list_maps_remote_errors_to_error_codes(monkeypatch):
    from jiuwenswarm.common.config_panel.remote_model_catalog import RemoteModelsError

    methods, channel = bind_plugin()
    handler = methods["models.remote_list"]

    def fake_fetch(api_base, api_key):
        raise RemoteModelsError("AUTH_FAILED", "authentication failed (HTTP 401); check the API key")

    monkeypatch.setattr(
        "jiuwenswarm.common.config_panel.remote_model_catalog.fetch_remote_models_sync", fake_fetch
    )
    await handler(channel, "req", {"api_base": "https://gw.example/v1", "api_key": "sk-bad"}, "session")
    kwargs = channel.send_response.call_args.kwargs
    assert kwargs["ok"] is False
    assert kwargs["code"] == "AUTH_FAILED"
    assert kwargs["error"] == "authentication failed (HTTP 401); check the API key"


@pytest.mark.asyncio
async def test_remote_list_wraps_unexpected_failures(monkeypatch):
    methods, channel = bind_plugin()
    handler = methods["models.remote_list"]

    def fake_fetch(api_base, api_key):
        raise httpx.ConnectError("boom")

    monkeypatch.setattr(
        "jiuwenswarm.common.config_panel.remote_model_catalog.fetch_remote_models_sync", fake_fetch
    )
    await handler(channel, "req", {"api_base": "https://gw.example/v1", "api_key": ""}, "session")
    kwargs = channel.send_response.call_args.kwargs
    assert kwargs["ok"] is False
    assert kwargs["code"] == "INTERNAL_ERROR"
    assert "boom" not in kwargs["error"]
