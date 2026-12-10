# coding: utf-8
"""Password storage: encrypted store when available, memory otherwise."""

from __future__ import annotations

from remote_ops.core.credentials import (
    PASSWORD_FIELD,
    CredentialVault,
    credential_name,
)


class FakeStore:
    """Stand-in for the host's encrypted CredentialStore."""

    def __init__(self) -> None:
        self.data: dict[str, dict[str, str]] = {}

    def save_token(self, name: str, key: str, value: str) -> None:
        self.data.setdefault(name, {})[key] = value

    def get_token(self, name: str, key: str) -> str | None:
        return self.data.get(name, {}).get(key)

    def delete_mcp(self, name: str) -> None:
        self.data.pop(name, None)


class BrokenStore:
    """A store that fails every operation."""

    def save_token(self, name, key, value):
        raise OSError("read-only")

    def get_token(self, name, key):
        raise OSError("read-only")

    def delete_mcp(self, name):
        raise OSError("read-only")


def test_credential_name_is_filesystem_safe():
    name = credential_name("deploy@10.0.0.5:22")
    assert ":" not in name
    assert "/" not in name
    assert "\\" not in name
    assert name == credential_name("deploy@10.0.0.5:22")
    assert name != credential_name("deploy@10.0.0.6:22")


def test_save_and_load_through_the_store():
    store = FakeStore()
    vault = CredentialVault(store)

    reference = vault.save("deploy@h:22", "s3cret")

    assert reference == credential_name("deploy@h:22")
    assert vault.persistent is True
    assert store.data[reference][PASSWORD_FIELD] == "s3cret"
    assert CredentialVault(store).load("deploy@h:22") == "s3cret"


def test_empty_password_is_not_stored():
    store = FakeStore()
    vault = CredentialVault(store)
    assert vault.save("deploy@h:22", "") is None
    assert store.data == {}


def test_forget_removes_the_document():
    store = FakeStore()
    vault = CredentialVault(store)
    vault.save("deploy@h:22", "s3cret")

    assert vault.forget("deploy@h:22") is True
    assert store.data == {}
    assert CredentialVault(store).load("deploy@h:22") is None


def test_memory_fallback_when_the_vault_is_disabled():
    vault = CredentialVault(disabled=True)

    assert vault.save("deploy@h:22", "s3cret") is None
    assert vault.persistent is False
    assert vault.load("deploy@h:22") == "s3cret"
    assert vault.forget("deploy@h:22") is True
    assert vault.load("deploy@h:22") is None


def test_a_broken_store_is_not_fatal():
    vault = CredentialVault(BrokenStore())

    assert vault.save("deploy@h:22", "s3cret") is None
    assert vault.load("deploy@h:22") == "s3cret"
    assert vault.forget("deploy@h:22") is True


def test_load_returns_none_for_an_unknown_target():
    assert CredentialVault(FakeStore()).load("nobody@h:22") is None


def test_explicit_reference_is_used_for_lookup():
    store = FakeStore()
    store.save_token("custom-name", PASSWORD_FIELD, "value")
    vault = CredentialVault(store)

    assert vault.load("deploy@h:22", "custom-name") == "value"


def test_disabled_via_environment(monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_REMOTE_OPS_NO_VAULT", "1")
    vault = CredentialVault()

    assert vault.save("deploy@h:22", "s3cret") is None
    assert vault.persistent is False
