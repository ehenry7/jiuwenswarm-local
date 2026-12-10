# coding: utf-8
"""Reading and editing the shared inventory document."""

from __future__ import annotations

import json

from remote_ops_ui.store import TargetStore, inventory_path

DOCUMENT = {
    "schema_version": 1,
    "targets": {
        "deploy@10.0.0.5:22": {
            "user": "deploy",
            "host": "10.0.0.5",
            "port": 22,
            "remote_root": "/srv/app",
            "name": "prod-api",
            "mode": "remote_only",
            "status": "bound",
            "via": "connect",
            "last_seen": 20.0,
        },
        "ops@10.0.0.9:22": {
            "user": "ops",
            "host": "10.0.0.9",
            "port": 22,
            "remote_root": ".",
            "name": "staging",
            "mode": "remote_only",
            "status": "observed",
            "via": "command",
            "last_seen": 10.0,
        },
    },
    "bindings": {"session-1": "deploy@10.0.0.5:22"},
}


def write_document(path, payload=DOCUMENT):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_missing_document_loads_empty(state_dir):
    store = TargetStore(state_dir / "remote_targets.json")
    assert store.load() == {"targets": {}, "bindings": {}}
    assert store.targets() == []
    assert store.binding("session-1") is None


def test_corrupt_document_loads_empty(state_dir):
    path = state_dir / "remote_targets.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")

    assert TargetStore(path).targets() == []


def test_targets_are_sorted_by_last_seen(state_dir):
    path = write_document(state_dir / "remote_targets.json")
    rows = TargetStore(path).targets()

    assert [row["key"] for row in rows] == ["deploy@10.0.0.5:22", "ops@10.0.0.9:22"]
    assert rows[0]["name"] == "prod-api"


def test_rows_carry_defaults(state_dir):
    path = state_dir / "remote_targets.json"
    write_document(path, {"targets": {"a@h:22": {"user": "a", "host": "h"}}, "bindings": {}})

    row = TargetStore(path).targets()[0]

    assert row["key"] == "a@h:22"
    assert row["name"] == "a@h:22"
    assert row["status"] == "observed"
    assert row["mode"] == "remote_only"
    assert row["remote_root"] == "."


def test_binding_is_read(state_dir):
    path = write_document(state_dir / "remote_targets.json")
    store = TargetStore(path)

    assert store.binding("session-1") == "deploy@10.0.0.5:22"
    assert store.binding("session-2") is None
    assert store.binding(None) is None


def test_bind_updates_the_document(state_dir):
    path = write_document(state_dir / "remote_targets.json")
    store = TargetStore(path)

    assert store.bind("session-2", "ops@10.0.0.9:22") is True
    assert store.binding("session-2") == "ops@10.0.0.9:22"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["bindings"]["session-2"] == "ops@10.0.0.9:22"


def test_bind_rejects_an_unknown_target(state_dir):
    path = write_document(state_dir / "remote_targets.json")
    store = TargetStore(path)

    assert store.bind("session-2", "ghost@10.9.9.9:22") is False
    assert store.binding("session-2") is None


def test_unbind_removes_only_that_session(state_dir):
    path = write_document(state_dir / "remote_targets.json")
    store = TargetStore(path)

    assert store.unbind("session-1") is True
    assert store.binding("session-1") is None
    assert store.unbind("session-1") is False


def test_forget_removes_the_target_and_its_bindings(state_dir):
    path = write_document(state_dir / "remote_targets.json")
    store = TargetStore(path)

    assert store.forget("deploy@10.0.0.5:22") is True
    assert store.binding("session-1") is None
    assert [row["key"] for row in store.targets()] == ["ops@10.0.0.9:22"]
    assert store.forget("deploy@10.0.0.5:22") is False


def test_write_is_atomic_and_keeps_other_keys(state_dir):
    path = write_document(state_dir / "remote_targets.json")
    store = TargetStore(path)
    store.bind("session-2", "ops@10.0.0.9:22")

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload["targets"]) == {"deploy@10.0.0.5:22", "ops@10.0.0.9:22"}
    assert payload["bindings"]["session-1"] == "deploy@10.0.0.5:22"
    assert "updated_at" in payload
    assert not list(path.parent.glob("*.tmp"))


def test_inventory_path_follows_the_environment(state_dir):
    assert inventory_path() == state_dir / "remote_targets.json"
