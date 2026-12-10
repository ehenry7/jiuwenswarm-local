# coding: utf-8
"""Reference parsing."""

from __future__ import annotations

import pytest

import remote_ops.core.reference as reference
from remote_ops.core.errors import InvalidReference
from remote_ops.core.reference import parse_reference


@pytest.fixture(autouse=True)
def _fixed_user(monkeypatch):
    monkeypatch.setattr(reference, "default_user", lambda: "localuser")


def test_user_and_host():
    ref = parse_reference("deploy@10.20.30.40")
    assert ref.user == "deploy"
    assert ref.host == "10.20.30.40"
    assert ref.port == 22
    assert ref.endpoint == "deploy@10.20.30.40:22"


def test_explicit_port():
    ref = parse_reference("deploy@host:2222")
    assert (ref.host, ref.port) == ("host", 2222)
    assert ref.endpoint == "deploy@host:2222"


def test_uri_scheme_and_trailing_slash():
    ref = parse_reference("ssh://deploy@host:2200/")
    assert (ref.user, ref.host, ref.port) == ("deploy", "host", 2200)


def test_bare_host_uses_local_user():
    ref = parse_reference("host.example.com")
    assert ref.user == "localuser"
    assert ref.host == "host.example.com"


def test_explicit_user_argument_wins():
    ref = parse_reference("host", user="root")
    assert ref.user == "root"


def test_ipv6_literal_with_port():
    ref = parse_reference("deploy@[::1]:2222")
    assert ref.port == 2222
    assert ref.host == "[::1]"


def test_empty_reference_rejected():
    with pytest.raises(InvalidReference):
        parse_reference("   ")


def test_missing_host_rejected():
    with pytest.raises(InvalidReference):
        parse_reference("deploy@")


def test_non_numeric_port_rejected():
    with pytest.raises(InvalidReference):
        parse_reference("deploy@host:ssh")


def test_port_out_of_range_rejected():
    with pytest.raises(InvalidReference):
        parse_reference("deploy@host:70000")


def test_unterminated_ipv6_rejected():
    with pytest.raises(InvalidReference):
        parse_reference("deploy@[::1")
