# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""CodeAgent agent: a harness provider driving ``codeagent --acp``.

Registering the provider makes ``codeagent`` an external agent kind the host can
start next to Claude Code and Codex; ``register_codeagent_provider`` is
idempotent so any startup path may call it.
"""

from __future__ import annotations

from .config import CodeAgentHarnessConfig
from .harness import CodeAgentHarness, PROVIDER_NAME, model_options
from .provider import CodeAgentHarnessProvider

_PACKAGE_REGISTERED = False


def register_codeagent_provider() -> None:
    """Register the ``codeagent`` harness provider in this process.

    Safe to call repeatedly and from any startup path. A name that is already
    built into openjiuwen cannot be registered and is left untouched.
    """
    global _PACKAGE_REGISTERED
    if _PACKAGE_REGISTERED:
        return
    from openjiuwen.harness_providers.factory import register_harness_provider

    try:
        register_harness_provider(PROVIDER_NAME, CodeAgentHarnessProvider)
    except ValueError:
        # The name is built in: keep the built-in binding.
        pass
    _PACKAGE_REGISTERED = True


__all__ = [
    "CodeAgentHarness",
    "CodeAgentHarnessConfig",
    "CodeAgentHarnessProvider",
    "PROVIDER_NAME",
    "model_options",
    "register_codeagent_provider",
]
