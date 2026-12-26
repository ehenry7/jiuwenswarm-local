# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Provider factory for the CodeAgent harness."""

from __future__ import annotations

from openjiuwen.harness_protocol import HarnessCard, JsonObject, ModelChoice

from .config import CodeAgentHarnessConfig
from .harness import CodeAgentHarness


class CodeAgentHarnessProvider:
    """Validate provider configuration and create an unstarted CodeAgent harness."""

    @property
    def card(self) -> HarnessCard:
        return CodeAgentHarness.card

    @staticmethod
    def create(config: JsonObject) -> CodeAgentHarness:
        return CodeAgentHarness(CodeAgentHarnessConfig.from_mapping(config))

    @staticmethod
    def model_config(choice: ModelChoice, *, fallback: ModelChoice | None = None) -> JsonObject:
        """Map a model choice onto the ``model`` the agent is started with.

        CodeAgent resolves its own endpoint, so only the model id is forwarded;
        an endpoint's ``api_base``/``api_key`` never travel to the CLI.

        Args:
            choice: Model the host selected.
            fallback: Unused; the agent has no auth fallback.

        Returns:
            The provider config fragment.
        """
        return {"model": choice.model} if choice.model else {}


__all__ = ["CodeAgentHarnessProvider"]
