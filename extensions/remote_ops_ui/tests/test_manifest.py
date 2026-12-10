# coding: utf-8
"""The manifest must satisfy the host's declaration rules."""

from __future__ import annotations

import json
from pathlib import Path

from jiuwenswarm.extensions_v2.webui.settings import SETTINGS_SLOT, parse_settings

PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def manifest():
    return json.loads((PACKAGE_ROOT / "manifest.json").read_text(encoding="utf-8"))


def test_manifest_identity():
    payload = manifest()
    assert payload["schemaVersion"] == 1
    assert payload["package_type"] == "extension"
    assert payload["package"]["id"] == "remote-ops.ui"
    assert payload["package"]["domain"] == "agentserver"
    assert payload["package"]["version"].count(".") == 2


def test_entry_module_exists():
    for extension in manifest()["extensions"]:
        module = PACKAGE_ROOT / extension["module"]
        assert module.is_file(), module
        assert extension["runtime"] == "backend"


def test_settings_declarations_are_valid():
    items = manifest()["ui"]["items"]
    settings_items = [item for item in items if item.get("slot") == SETTINGS_SLOT]

    assert len(settings_items) == 2
    parsed = [parse_settings(item) for item in settings_items]
    kinds = [entry["kind"] for entry in parsed]
    assert kinds == ["section", "item"]
    assert parsed[1]["location"]["section"] == settings_items[0]["id"]
    assert parsed[1]["scope"] == "application"
    assert parsed[1]["instance_key"] == "remote-targets"


def test_every_ui_item_is_a_slot_contribution():
    for item in manifest()["ui"]["items"]:
        assert item["type"] == "web.slot.contribution"
        assert item["slot"] == SETTINGS_SLOT
        assert isinstance(item["order"], int)


def test_display_text_is_bilingual():
    display = manifest()["display"]
    for field in ("name", "description"):
        assert set(display[field]) == {"zh", "en"}
    assert display["events"], "declared events must be listed for the settings page"
