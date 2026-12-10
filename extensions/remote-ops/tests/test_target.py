# coding: utf-8
"""Target record normalisation and serialisation."""

from __future__ import annotations

import pytest

from remote_ops.core.target import RemoteTarget, normalize_remote_root


def test_defaults_are_remote_only():
    target = RemoteTarget(user="deploy", host="10.0.0.5")
    assert target.mode == "remote_only"
    assert target.is_remote_only is True
    assert target.port == 22
    assert target.status == "bound"
    assert target.via == "connect"


def test_key_and_display():
    target = RemoteTarget(user="deploy", host="h1", port=2222, name="prod-api")
    assert target.key == "deploy@h1:2222"
    assert target.display == "prod-api"


def test_default_name_is_a_slug():
    target = RemoteTarget(user="Deploy.Bot", host="Host_One")
    assert target.name == "deploy-bot-host-one"


def test_remote_root_normalisation():
    assert normalize_remote_root("") == "."
    assert normalize_remote_root("  ") == "."
    assert normalize_remote_root("/srv/app/") == "/srv/app"
    assert normalize_remote_root("/srv/./app") == "/srv/app"
    assert normalize_remote_root("~") == "~"


def test_invalid_mode_rejected():
    with pytest.raises(ValueError):
        RemoteTarget(user="u", host="h", mode="local")


def test_missing_user_or_host_rejected():
    with pytest.raises(ValueError):
        RemoteTarget(user="", host="h")
    with pytest.raises(ValueError):
        RemoteTarget(user="u", host="")


def test_touch_sets_first_seen_once():
    target = RemoteTarget(user="u", host="h")
    target.touch(now=100.0)
    assert target.first_seen == 100.0
    assert target.last_seen == 100.0
    target.touch(now=200.0)
    assert target.first_seen == 100.0
    assert target.last_seen == 200.0


def test_roundtrip_ignores_unknown_keys():
    target = RemoteTarget(user="u", host="h", remote_root="/srv/x", name="box")
    payload = target.to_dict()
    payload["unknown_field"] = "ignored"
    restored = RemoteTarget.from_dict(payload)
    assert restored == target


def test_capabilities_survive_roundtrip():
    target = RemoteTarget(user="u", host="h", capabilities={"os": "Linux", "has_rg": True})
    restored = RemoteTarget.from_dict(target.to_dict())
    assert restored.capabilities == {"os": "Linux", "has_rg": True}
