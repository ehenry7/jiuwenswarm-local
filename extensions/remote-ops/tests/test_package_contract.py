# coding: utf-8
"""Package contract: the real harness loader must accept this plugin.

These tests exercise the same path the runtime uses (``find_plugin_manifest`` →
``load_plugin_package`` → ``resolve_plugin_parts``), which is the only way to
prove that the manifest schema and the intra-package relative imports are
correct.
"""

from __future__ import annotations

from pathlib import Path

from openjiuwen.harness.rails.base import DeepAgentRail
from openjiuwen.harness.resources.extension_loader import (
    find_plugin_manifest,
    load_plugin_package,
)
from openjiuwen.harness.resources.extension_resolver import resolve_plugin_parts
from openjiuwen.harness.schema.build_context import BuildContext

PACKAGE_DIR = Path(__file__).resolve().parents[1]


def load_spec():
    """Load the plugin manifest through the harness loader."""
    return load_plugin_package(find_plugin_manifest(PACKAGE_DIR))


def build_parts():
    """Materialize the plugin into live tools and rails."""
    return resolve_plugin_parts(
        load_spec(),
        BuildContext(language="en", extras={"source_root": str(PACKAGE_DIR)}),
    )


def test_manifest_is_found():
    manifest = find_plugin_manifest(PACKAGE_DIR)
    assert manifest.name == "manifest.json"
    assert manifest.parent == PACKAGE_DIR


def test_manifest_identity():
    spec = load_spec()
    assert spec.id == "remote-ops"
    assert len(spec.tools) == 2
    assert len(spec.rails) == 2


def test_tool_materializes_with_a_card():
    parts = build_parts()
    assert len(parts.tools) == 2
    cards = {tool.card.name: tool.card for tool in parts.tools}
    assert set(cards) == {"remote_connect", "remote_targets"}
    for name, card in cards.items():
        assert card.id == name
        assert card.input_params["type"] == "object"


def test_rails_materialize_as_deep_agent_rails():
    parts = build_parts()
    assert len(parts.rails) == 2
    for rail in parts.rails:
        assert isinstance(rail, DeepAgentRail)
        assert rail.get_callbacks(), "every rail must expose at least one hook"
    names = {type(rail).__name__ for rail in parts.rails}
    assert names == {"RemoteOpsRail", "RemoteContextRail"}


def test_no_mcp_or_prompt_side_effects():
    parts = build_parts()
    assert parts.mcps == []
    assert parts.prompt_sections == []
    assert parts.skills == []
