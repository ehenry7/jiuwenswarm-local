# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
"""Model setup Web-channel RPCs (custom endpoint bulk model install)."""

from __future__ import annotations

import asyncio
from typing import Any

from agent_gateway.extensions.sdk import ApplicationPluginExtension, ApplicationPluginServices


class ModelSetupApplicationPlugin(ApplicationPluginExtension):
    """Expose the remote model catalog lookup through the Web channel."""

    plugin_id = "model-setup"

    async def initialize(self, config: Any) -> None:
        del config

    async def shutdown(self) -> None:
        return None

    def bind_web_channel(
        self,
        channel: Any,
        services: ApplicationPluginServices,
    ) -> None:
        async def remote_list(ws, req_id, params, session_id):  # noqa: ANN001 - channel handler signature
            del session_id
            from jiuwenswarm.common.config_panel.remote_model_catalog import (
                RemoteModelsError,
                fetch_remote_models_sync,
            )

            if not isinstance(params, dict):
                await channel.send_response(
                    ws, req_id, ok=False, error="params must be an object", code="BAD_REQUEST",
                )
                return
            api_base = params.get("api_base")
            api_key = params.get("api_key")
            if not isinstance(api_base, str) or not api_base.strip():
                await channel.send_response(
                    ws, req_id, ok=False, error="api_base is required", code="BAD_REQUEST",
                )
                return
            if api_key is not None and not isinstance(api_key, str):
                await channel.send_response(
                    ws, req_id, ok=False, error="api_key must be a string", code="BAD_REQUEST",
                )
                return
            try:
                # httpx blocks; keep the event loop responsive during the probe.
                models = await asyncio.to_thread(fetch_remote_models_sync, api_base, api_key or "")
            except RemoteModelsError as exc:
                await channel.send_response(ws, req_id, ok=False, error=exc.message, code=exc.code)
                return
            except Exception as exc:  # noqa: BLE001 - never echo endpoint or credentials
                await channel.send_response(
                    ws, req_id, ok=False,
                    error=f"the model catalog request failed ({type(exc).__name__})",
                    code="INTERNAL_ERROR",
                )
                return
            await channel.send_response(ws, req_id, ok=True, payload={"models": models, "source": "remote"})

        channel.register_method("models.remote_list", remote_list, local_only=True)


async def register_extensions(registry: Any) -> list[ModelSetupApplicationPlugin]:
    extension = ModelSetupApplicationPlugin()
    registry.register_application_plugin(extension)
    return [extension]
