# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Unit tests for the CodeAgent harness provider's config and catalog mapping."""

from __future__ import annotations

from jiuwenswarm.agents.harness.codeagent import (
    CodeAgentHarnessConfig,
    CodeAgentHarnessProvider,
    model_options,
    register_codeagent_provider,
)


def test_config_defaults():
    config = CodeAgentHarnessConfig.from_mapping(None)
    assert config.cli_path == ""
    assert config.permission_mode == "default"
    assert config.event_buffer_capacity == 1024


def test_config_reads_known_keys_and_ignores_unknown():
    config = CodeAgentHarnessConfig.from_mapping(
        {
            "cli_path": "C:/tools/codeagent.bat",
            "cwd": "C:/work",
            "model": "m1",
            "permission_mode": "plan",
            "env": {"A": 1},
            "event_buffer_capacity": "8",
            "prompt_timeout_s": 30,
            "not_a_real_key": True,
        }
    )
    assert config.cli_path == "C:/tools/codeagent.bat"
    assert config.cwd == "C:/work"
    assert config.model == "m1"
    assert config.permission_mode == "plan"
    assert config.env == {"A": "1"}
    assert config.event_buffer_capacity == 8
    assert config.prompt_timeout_s == 30.0


def test_config_rejects_non_positive_numbers():
    config = CodeAgentHarnessConfig.from_mapping({"event_buffer_capacity": 0, "prompt_timeout_s": -1})
    assert config.event_buffer_capacity == 1024
    assert config.prompt_timeout_s == 900.0


def test_config_accepts_codeagent_path_alias():
    assert CodeAgentHarnessConfig.from_mapping({"codeagent_path": "/usr/bin/codeagent"}).cli_path == "/usr/bin/codeagent"


def test_model_options_maps_acp_catalog():
    options = model_options({"models": [{"value": "w3/model", "displayName": "Model", "description": "d"}]})
    assert len(options) == 1
    assert options[0].model_id == "w3/model"
    assert options[0].display_name == "Model"


def test_model_options_skips_entries_without_an_id():
    assert model_options({"models": [{"displayName": "x"}, "junk"]}) == ()
    assert model_options(None) == ()


def test_provider_exposes_its_card():
    assert CodeAgentHarnessProvider().card.name == "codeagent"


def test_registration_is_idempotent_and_visible():
    from openjiuwen.harness_providers.factory import available_providers

    register_codeagent_provider()
    register_codeagent_provider()
    assert "codeagent" in available_providers()
