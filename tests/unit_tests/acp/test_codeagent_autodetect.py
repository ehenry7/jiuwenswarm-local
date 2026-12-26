# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Unit tests for CodeAgent CLI ACP profile auto-detection."""

from __future__ import annotations

import pytest

from jiuwenswarm.common import acp_autodetect
from jiuwenswarm.common import config as config_module


@pytest.fixture(autouse=True)
def _clear_switches(monkeypatch):
    """Keep the developer's own environment from steering the switch tests."""
    monkeypatch.delenv(acp_autodetect.AUTODETECT_ENV, raising=False)


def _install_fake(monkeypatch, path: str) -> None:
    monkeypatch.setattr(acp_autodetect, "find_codeagent_command", lambda: path)


def test_injects_codeagent_profile_when_detected(monkeypatch):
    _install_fake(monkeypatch, r"C:\Program Files\CodeAgentCLI\codeagent.bat")
    config: dict = {}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert config["acp_agents"] == {
        "codeagent": {
            "command": r"C:\Program Files\CodeAgentCLI\codeagent.bat",
            "args": ["--acp"],
        }
    }


def test_adds_profile_alongside_existing_profiles(monkeypatch):
    _install_fake(monkeypatch, "/opt/CodeAgentCLI/codeagent")
    config = {"acp_agents": {"codex": {"command": "npx", "args": []}}}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert set(config["acp_agents"]) == {"codex", "codeagent"}
    assert config["acp_agents"]["codex"]["command"] == "npx"


def test_explicit_codeagent_profile_wins(monkeypatch):
    _install_fake(monkeypatch, "/detected/codeagent")
    explicit = {"command": "C:\\custom\\codeagent.bat", "args": ["--acp", "--debug"]}
    config = {"acp_agents": {"codeagent": dict(explicit)}}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert config["acp_agents"]["codeagent"] == explicit


def test_no_injection_when_cli_not_installed(monkeypatch):
    _install_fake(monkeypatch, None)
    config: dict = {}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert "acp_agents" not in config


def test_environment_switch_disables_detection(monkeypatch):
    _install_fake(monkeypatch, "/detected/codeagent")
    monkeypatch.setenv(acp_autodetect.AUTODETECT_ENV, "0")
    config: dict = {}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert "acp_agents" not in config


def test_config_switch_disables_detection(monkeypatch):
    _install_fake(monkeypatch, "/detected/codeagent")
    config = {acp_autodetect.AUTODETECT_CONFIG_KEY: False}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert "acp_agents" not in config


@pytest.mark.parametrize("switch", [True, "true", "yes", "1", "", None])
def test_truthy_switches_keep_detection_enabled(monkeypatch, switch):
    _install_fake(monkeypatch, "/detected/codeagent")
    config = {acp_autodetect.AUTODETECT_CONFIG_KEY: switch}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert "codeagent" in config["acp_agents"]


def test_non_mapping_acp_agents_is_left_alone(monkeypatch):
    _install_fake(monkeypatch, "/detected/codeagent")
    config = {"acp_agents": ["not-a-mapping"]}

    acp_autodetect.apply_auto_detected_acp_agents(config)

    assert config["acp_agents"] == ["not-a-mapping"]


def test_none_config_is_ignored(monkeypatch):
    _install_fake(monkeypatch, "/detected/codeagent")

    acp_autodetect.apply_auto_detected_acp_agents(None)


def test_windows_path_prefers_wrapper_over_extensionless_shim(monkeypatch, tmp_path):
    shim = tmp_path / "codeagent"
    shim.write_text("#!/bin/bash\n", encoding="utf-8")
    wrapper = tmp_path / "codeagent.bat"
    wrapper.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setattr(acp_autodetect.sys, "platform", "win32")
    monkeypatch.setattr(
        acp_autodetect.shutil,
        "which",
        lambda name: str(wrapper) if name == "codeagent.bat" else None,
    )

    assert acp_autodetect._windows_path_command("codeagent") == str(wrapper)


def test_windows_path_resolves_sibling_batch_file(monkeypatch, tmp_path):
    shim = tmp_path / "codeagent"
    shim.write_text("#!/bin/bash\n", encoding="utf-8")
    wrapper = tmp_path / "codeagent.bat"
    wrapper.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setattr(acp_autodetect.sys, "platform", "win32")
    monkeypatch.setattr(
        acp_autodetect.shutil, "which", lambda name: str(shim) if name == "codeagent" else None
    )

    assert acp_autodetect._windows_path_command("codeagent") == str(wrapper)


def test_windows_default_install_dir_fallback(monkeypatch, tmp_path):
    install = tmp_path / "CodeAgentCLI" / "codeagent.bat"
    install.parent.mkdir()
    install.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setattr(acp_autodetect.sys, "platform", "win32")
    monkeypatch.setattr(acp_autodetect.shutil, "which", lambda name: None)
    monkeypatch.setattr(acp_autodetect, "_windows_install_paths", lambda: (install,))

    assert acp_autodetect._find_codeagent_command_uncached() == str(install)


def test_windows_without_any_install_returns_none(monkeypatch, tmp_path):
    monkeypatch.setattr(acp_autodetect.sys, "platform", "win32")
    monkeypatch.setattr(acp_autodetect.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        acp_autodetect, "_windows_install_paths", lambda: (tmp_path / "missing.bat",)
    )

    assert acp_autodetect._find_codeagent_command_uncached() is None


def test_get_config_exposes_detected_profile(monkeypatch):
    """The tool gate reads get_config, so the profile must appear there."""
    _install_fake(monkeypatch, r"C:\Program Files\CodeAgentCLI\codeagent.bat")
    monkeypatch.setattr(
        config_module, "_read_with_retry", lambda _path: {"models": {}}
    )

    config = config_module.get_config()

    assert config["acp_agents"]["codeagent"]["command"].endswith("codeagent.bat")
    assert config["acp_agents"]["codeagent"]["args"] == ["--acp"]


def test_get_config_honours_environment_switch(monkeypatch):
    _install_fake(monkeypatch, "/detected/codeagent")
    monkeypatch.setenv(acp_autodetect.AUTODETECT_ENV, "0")
    monkeypatch.setattr(
        config_module, "_read_with_retry", lambda _path: {"models": {}}
    )

    config = config_module.get_config()

    assert "acp_agents" not in config
