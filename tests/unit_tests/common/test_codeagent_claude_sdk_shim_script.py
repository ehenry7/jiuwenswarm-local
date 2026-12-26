# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Tests for the CodeAgent-backed claude_agent_sdk installer.

The installer is a standalone script, so it is loaded by path. Every test uses
an explicit target directory: the ambient interpreter may hold a real SDK and
must never influence these cases.
"""

from __future__ import annotations

import importlib.util
import json
from argparse import Namespace
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "codeagent_claude_sdk_shim.py"


@pytest.fixture(scope="module")
def shim_script():
    spec = importlib.util.spec_from_file_location("codeagent_claude_sdk_shim", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _args(target: Path, **overrides):
    base = {
        "target": str(target),
        "cli_path": None,
        "version": None,
        "force": False,
        "replace": False,
    }
    base.update(overrides)
    return Namespace(**base)


def test_install_writes_package_and_state(shim_script, tmp_path):
    assert shim_script.command_install(_args(tmp_path)) == 0
    package = tmp_path / "claude_agent_sdk"
    assert (package / "__init__.py").is_file()
    assert (package / "_cli_version.py").is_file()
    assert shim_script.is_shim(package)
    state = json.loads((tmp_path / "codeagent-claude-sdk-shim.json").read_text(encoding="utf-8"))
    assert state["shim"] == shim_script.SHIM_ID
    assert state["real_sdk_backup"] == ""


def test_install_skips_an_existing_shim(shim_script, tmp_path):
    assert shim_script.command_install(_args(tmp_path)) == 0
    marker = tmp_path / "claude_agent_sdk" / "__init__.py"
    marker.write_text("# edited\n", encoding="utf-8")
    assert shim_script.command_install(_args(tmp_path)) == 0
    assert marker.read_text(encoding="utf-8") == "# edited\n"


def test_install_reinstalls_with_force(shim_script, tmp_path):
    assert shim_script.command_install(_args(tmp_path)) == 0
    marker = tmp_path / "claude_agent_sdk" / "__init__.py"
    marker.write_text("# edited\n", encoding="utf-8")
    assert shim_script.command_install(_args(tmp_path, force=True)) == 0
    assert marker.read_text(encoding="utf-8") != "# edited\n"


def test_install_refuses_a_real_sdk(shim_script, tmp_path):
    real = tmp_path / "claude_agent_sdk"
    real.mkdir()
    (real / "__init__.py").write_text("REAL = True\n", encoding="utf-8")
    assert shim_script.command_install(_args(tmp_path)) == shim_script.EXIT_REFUSED
    assert (real / "__init__.py").read_text(encoding="utf-8") == "REAL = True\n"


def test_replace_moves_the_real_sdk_aside(shim_script, tmp_path):
    real = tmp_path / "claude_agent_sdk"
    real.mkdir()
    (real / "__init__.py").write_text("REAL = True\n", encoding="utf-8")
    assert shim_script.command_install(_args(tmp_path, replace=True)) == 0
    backup = tmp_path / "claude_agent_sdk.real-backup"
    assert (backup / "__init__.py").read_text(encoding="utf-8") == "REAL = True\n"
    assert shim_script.is_shim(tmp_path / "claude_agent_sdk")
    state = json.loads((tmp_path / "codeagent-claude-sdk-shim.json").read_text(encoding="utf-8"))
    assert state["real_sdk_backup"] == str(backup)


def test_uninstall_removes_the_shim(shim_script, tmp_path):
    assert shim_script.command_install(_args(tmp_path)) == 0
    assert shim_script.command_uninstall(_args(tmp_path)) == 0
    assert not (tmp_path / "claude_agent_sdk").exists()
    assert not (tmp_path / "codeagent-claude-sdk-shim.json").exists()


def test_uninstall_restores_the_real_sdk(shim_script, tmp_path):
    real = tmp_path / "claude_agent_sdk"
    real.mkdir()
    (real / "__init__.py").write_text("REAL = True\n", encoding="utf-8")
    assert shim_script.command_install(_args(tmp_path, replace=True)) == 0
    assert shim_script.command_uninstall(_args(tmp_path)) == 0
    assert (real / "__init__.py").read_text(encoding="utf-8") == "REAL = True\n"
    assert not (tmp_path / "claude_agent_sdk.real-backup").exists()


def test_uninstall_refuses_a_foreign_package(shim_script, tmp_path):
    real = tmp_path / "claude_agent_sdk"
    real.mkdir()
    (real / "__init__.py").write_text("REAL = True\n", encoding="utf-8")
    assert shim_script.command_uninstall(_args(tmp_path)) == shim_script.EXIT_REFUSED
    assert (real / "__init__.py").is_file()


def test_uninstall_without_install_is_a_no_op(shim_script, tmp_path):
    assert shim_script.command_uninstall(_args(tmp_path)) == 0


def test_status_reports_the_installed_shim(shim_script, tmp_path, capsys):
    assert shim_script.command_install(_args(tmp_path)) == 0
    capsys.readouterr()
    assert shim_script.command_status(_args(tmp_path)) == 0
    output = capsys.readouterr().out
    assert "shim source" in output


def test_shim_source_is_shipped_with_the_package(shim_script):
    source = shim_script.SOURCE_ROOT / "claude_agent_sdk"
    for name in ("__init__.py", "_acp.py", "_types.py", "_cli_version.py", "_shim.py"):
        assert (source / name).is_file(), name
    assert (source / "_internal" / "transport" / "subprocess_cli.py").is_file()
