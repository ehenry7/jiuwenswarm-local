# coding: utf-8
"""Inventory persistence, automatic registration and bindings."""

from __future__ import annotations

import json

import pytest

from remote_ops.core.errors import InvalidReference
from remote_ops.core.inventory import Inventory
from remote_ops.core.state import inventory_path, read_json
from remote_ops.core.target import RemoteTarget


def make_target(**overrides) -> RemoteTarget:
    payload = {"user": "deploy", "host": "10.0.0.5", "remote_root": "/srv/app"}
    payload.update(overrides)
    return RemoteTarget(**payload)


def test_register_persists_without_confirmation(tmp_path):
    path = tmp_path / "state" / "remote_targets.json"
    inventory = Inventory(path).load()

    registered = inventory.register(make_target(), bind_session="session-1")

    assert registered.status == "bound"
    assert path.exists()
    document = json.loads(path.read_text(encoding="utf-8"))
    assert "deploy@10.0.0.5:22" in document["targets"]
    assert document["bindings"]["session-1"] == "deploy@10.0.0.5:22"


def test_reload_reads_the_same_state(tmp_path):
    path = tmp_path / "remote_targets.json"
    Inventory(path).load().register(make_target(), bind_session="s1")

    reloaded = Inventory(path).load()

    assert reloaded.get("deploy@10.0.0.5:22") is not None
    assert reloaded.binding("s1") is not None
    assert reloaded.binding("unknown") is None


def test_reregister_keeps_first_seen_and_updates_last_seen(tmp_path):
    path = tmp_path / "remote_targets.json"
    inventory = Inventory(path).load()

    first = inventory.register(make_target())
    original_first_seen = first.first_seen

    second = inventory.register(make_target(remote_root="/srv/other"))

    assert second.first_seen == original_first_seen
    assert second.last_seen >= first.last_seen
    assert second.remote_root == "/srv/other"
    assert len(inventory.targets()) == 1


def test_observe_does_not_bind(tmp_path):
    inventory = Inventory(tmp_path / "t.json").load()

    observed = inventory.observe(make_target(host="jump.example.com"))

    assert observed.status == "observed"
    assert observed.via == "command"
    assert inventory.binding("s1") is None
    assert len(inventory.targets()) == 1


def test_observe_never_downgrades_a_bound_target(tmp_path):
    inventory = Inventory(tmp_path / "t.json").load()
    inventory.register(make_target(), bind_session="s1")

    inventory.observe(make_target())

    assert inventory.get("deploy@10.0.0.5:22").status == "bound"


def test_bind_unknown_target_raises(tmp_path):
    inventory = Inventory(tmp_path / "t.json").load()

    with pytest.raises(InvalidReference):
        inventory.bind("s1", "deploy@nowhere:22")


def test_unbind_reports_whether_a_binding_existed(tmp_path):
    inventory = Inventory(tmp_path / "t.json").load()
    inventory.register(make_target(), bind_session="s1")

    assert inventory.unbind("s1") is True
    assert inventory.unbind("s1") is False


def test_remove_drops_bindings(tmp_path):
    inventory = Inventory(tmp_path / "t.json").load()
    inventory.register(make_target(), bind_session="s1")

    assert inventory.remove("deploy@10.0.0.5:22") is True
    assert inventory.binding("s1") is None
    assert inventory.remove("deploy@10.0.0.5:22") is False


def test_corrupt_document_is_moved_aside(tmp_path):
    path = tmp_path / "remote_targets.json"
    path.write_text("{not json", encoding="utf-8")

    inventory = Inventory(path).load()

    assert inventory.targets() == []
    assert not path.exists()
    backups = list(tmp_path.glob("remote_targets.json.corrupt-*"))
    assert len(backups) == 1


def test_targets_sorted_by_last_seen(tmp_path, monkeypatch):
    inventory = Inventory(tmp_path / "t.json").load()
    inventory.register(make_target(host="old"))
    inventory.register(make_target(host="new"))

    hosts = [target.host for target in inventory.targets()]

    assert hosts[0] == "new"


def test_env_override_controls_inventory_path(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_REMOTE_OPS_DIR", str(tmp_path / "override"))
    assert inventory_path() == tmp_path / "override" / "remote_targets.json"


def test_snapshot_is_json_safe(tmp_path):
    inventory = Inventory(tmp_path / "t.json").load()
    inventory.register(make_target(), bind_session="s1")

    snapshot = inventory.snapshot()

    assert json.dumps(snapshot)
    assert snapshot["targets"][0]["key_path"] is None


def test_read_json_missing_file_returns_none(tmp_path):
    assert read_json(tmp_path / "absent.json") is None
