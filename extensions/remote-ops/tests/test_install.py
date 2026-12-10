# coding: utf-8
"""Import and install the package through the real extension manager.

``tests/test_package_contract.py`` proves the harness *loader* accepts the
manifest. This module proves the *manager* accepts the package: the upload flow
in the web UI is ``import_plugin_package_checked`` followed by
``install_plugin_package``, and a package that loads but cannot be imported is
still unusable.

Everything runs against a throwaway workspace. ``extension_package_manager``
resolves its roots through ``get_agent_workspace_dir``, so replacing that one
function keeps every write inside ``tmp_path`` and away from the developer's own
data directory.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from openjiuwen.harness.resources.extension_loader import (
    find_plugin_manifest,
    load_plugin_package,
)
from openjiuwen.harness.resources.extension_resolver import resolve_plugin_parts
from openjiuwen.harness.schema.build_context import BuildContext

from jiuwenswarm.server.runtime import extension_package_manager as epm
from jiuwenswarm.server.runtime.marketplace.hub_client import HubNotFoundError
from jiuwenswarm.server.runtime.mcp import marketplace as mcp_marketplace
from jiuwenswarm.server.runtime.mcp import registry as mcp_registry

PACKAGE_DIR = Path(__file__).resolve().parents[1]
PACKAGE_ID = "remote-ops"

#: Source files that never belong in an install copy.
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    """Redirect every package root into ``tmp_path``."""
    monkeypatch.setattr(epm, "get_agent_workspace_dir", lambda *args, **kwargs: tmp_path)
    return tmp_path


def local_root(workspace: Path) -> Path:
    return workspace / "plugins" / "plugin_packages" / "local"


def marketplace_file(workspace: Path) -> Path:
    return workspace / "plugins" / "plugin_packages" / "marketplace.json"


def entries(workspace: Path) -> list[dict]:
    if not marketplace_file(workspace).is_file():
        return []
    return json.loads(marketplace_file(workspace).read_text(encoding="utf-8"))["plugins"]


def do_import(path: Path) -> dict:
    return asyncio.run(epm.import_plugin_package_checked({"path": str(path)}))


def copy_package(workspace: Path, *, drop_readme: bool = False, connectors: list[str] | None = None) -> Path:
    """Copy the package next to the workspace and mutate the copy."""
    target = workspace / "incoming" / PACKAGE_ID
    shutil.copytree(PACKAGE_DIR, target, ignore=IGNORED)
    if drop_readme:
        (target / "README.md").unlink()
    if connectors is not None:
        manifest_path = target / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["mcps"] = [{"connector": name} for name in connectors]
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return target


def test_import_copies_the_package_into_the_workspace(workspace):
    result = do_import(PACKAGE_DIR)

    assert result == {"id": PACKAGE_ID}
    installed = local_root(workspace) / PACKAGE_ID
    assert installed.is_dir()
    for name in ("manifest.json", "README.md", "core", "tools", "rails"):
        assert (installed / name).exists(), name


def test_import_records_a_not_installed_marketplace_entry(workspace):
    do_import(PACKAGE_DIR)

    assert entries(workspace) == [{"id": PACKAGE_ID, "source": "local", "installed": False}]


def test_imported_copy_still_loads_through_the_harness(workspace):
    """The copy must be self-contained: a missing module would surface here."""
    do_import(PACKAGE_DIR)
    installed = local_root(workspace) / PACKAGE_ID

    spec = load_plugin_package(find_plugin_manifest(installed))
    parts = resolve_plugin_parts(
        spec,
        BuildContext(language="en", extras={"source_root": str(installed)}),
    )

    assert spec.id == PACKAGE_ID
    assert {tool.card.name for tool in parts.tools} == {"remote_connect", "remote_targets"}
    assert {type(rail).__name__ for rail in parts.rails} == {"RemoteOpsRail", "RemoteContextRail"}


def test_import_rejects_a_second_copy_of_the_same_id(workspace):
    do_import(PACKAGE_DIR)

    with pytest.raises(ValueError):
        do_import(PACKAGE_DIR)

    assert len(entries(workspace)) == 1


def test_import_requires_a_readme(workspace):
    """The manager refuses a plugin without README.md before copying it."""
    incoming = copy_package(workspace, drop_readme=True)

    with pytest.raises(ValueError, match="README"):
        do_import(incoming)

    assert not (local_root(workspace) / PACKAGE_ID).exists()
    assert entries(workspace) == []


def test_import_requires_an_absolute_path(workspace):
    """The manager rejects relative paths (message is localized, so match the type)."""
    with pytest.raises(ValueError):
        do_import(Path("extensions") / PACKAGE_ID)

    assert entries(workspace) == []


def test_unknown_connector_rolls_the_import_back(workspace, monkeypatch):
    """A connector no catalogue can resolve must not leave a half-imported package."""

    async def not_found(name, *args, **kwargs):
        raise HubNotFoundError(name)

    monkeypatch.setattr(mcp_registry, "get_mcp", lambda name: None)
    monkeypatch.setattr(mcp_marketplace, "show_mcp_with_hub", not_found)
    incoming = copy_package(workspace, connectors=["missing-connector"])

    with pytest.raises(ValueError, match="missing-connector"):
        do_import(incoming)

    assert not (local_root(workspace) / PACKAGE_ID).exists()
    assert entries(workspace) == []


def test_install_flips_the_marketplace_entry(workspace):
    """The second half of the upload flow: install marks the package installed."""
    do_import(PACKAGE_DIR)

    epm.install_plugin_package({"id": PACKAGE_ID})

    assert entries(workspace) == [{"id": PACKAGE_ID, "source": "local", "installed": True}]
