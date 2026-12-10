# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Coverage for the OS trust-store bridge used by corporate TLS interception."""

from __future__ import annotations

import ssl
import sys
from pathlib import Path

import pytest

from jiuwenswarm.agents.harness.common.tools import ssl_config


@pytest.fixture(autouse=True)
def _reset_bundle_cache(monkeypatch):
    """Each test starts from an unresolved bundle cache."""
    monkeypatch.setattr(ssl_config, "_bundle_resolved", False)
    monkeypatch.setattr(ssl_config, "_resolved_bundle", None)
    for key in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", ssl_config.CA_BUNDLE_ENV):
        monkeypatch.delenv(key, raising=False)


def _write_bundle(path: Path, marker: str) -> Path:
    path.write_text(f"{ssl_config._PEM_CERT_MARKER}\n{marker}\n", encoding="utf-8")
    return path


def _first_cert_block() -> str:
    """Return one real certificate block so ssl can load the merged bundle."""
    import certifi

    text = Path(certifi.where()).read_text(encoding="utf-8")
    start = text.index(ssl_config._PEM_CERT_MARKER)
    end = text.index("-----END CERTIFICATE-----", start)
    return text[start : end + len("-----END CERTIFICATE-----")]


def test_explicit_bundle_env_wins(monkeypatch, tmp_path):
    explicit = _write_bundle(tmp_path / "corporate.pem", "explicit")
    monkeypatch.setenv(ssl_config.CA_BUNDLE_ENV, str(explicit))

    assert ssl_config.get_ca_bundle() == str(explicit)


def test_missing_explicit_bundle_falls_back_to_merge(monkeypatch, tmp_path):
    monkeypatch.setenv(ssl_config.CA_BUNDLE_ENV, str(tmp_path / "absent.pem"))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "absent2.pem"))
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", _first_cert_block)
    monkeypatch.setattr(
        ssl_config, "_certifi_bundle_text", lambda: ssl_config._PEM_CERT_MARKER
    )

    bundle = ssl_config.get_ca_bundle()

    assert bundle is not None
    assert Path(bundle).is_file()


def test_merge_returns_none_without_os_roots(monkeypatch):
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", lambda: "")
    monkeypatch.setattr(
        ssl_config, "_certifi_bundle_text", lambda: ssl_config._PEM_CERT_MARKER
    )

    assert ssl_config._merge_bundle_text() is None
    assert ssl_config.get_ca_bundle() is None


def test_merge_keeps_certifi_and_appends_os_roots(monkeypatch):
    certifi_block = _first_cert_block()
    # A second, distinct certificate stands in for a corporate root.
    os_block = certifi_block.replace("MII", "MJJ", 1) if "MII" in certifi_block else certifi_block
    monkeypatch.setattr(ssl_config, "_certifi_bundle_text", lambda: certifi_block)
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", lambda: os_block)

    merged = ssl_config._merge_bundle_text()

    assert merged is not None
    assert merged.startswith(certifi_block.rstrip())
    assert merged.count(ssl_config._PEM_CERT_MARKER) == 2


def test_bundle_is_cached_under_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("JIUWENSWARM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", _first_cert_block)

    bundle = Path(ssl_config.get_ca_bundle())

    assert bundle == tmp_path / "config" / "ca" / "trusted-ca-bundle.pem"
    assert bundle.is_file()
    assert bundle.is_relative_to(tmp_path)


def test_cached_bundle_is_reused_when_store_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("JIUWENSWARM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", _first_cert_block)
    first = Path(ssl_config.get_ca_bundle())
    first_mtime = first.stat().st_mtime_ns

    monkeypatch.setattr(ssl_config, "_bundle_resolved", False)
    monkeypatch.setattr(ssl_config, "_resolved_bundle", None)
    second = Path(ssl_config.get_ca_bundle())

    assert second == first
    assert second.stat().st_mtime_ns == first_mtime


def test_bootstrap_exports_bundle_to_http_clients(monkeypatch, tmp_path):
    monkeypatch.setenv("JIUWENSWARM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", _first_cert_block)

    bundle = ssl_config.bootstrap_trust_store()

    assert bundle
    assert ssl_config.os.environ["SSL_CERT_FILE"] == bundle
    assert ssl_config.os.environ["REQUESTS_CA_BUNDLE"] == bundle
    assert ssl_config.os.environ["CURL_CA_BUNDLE"] == bundle


def test_bootstrap_keeps_operator_override(monkeypatch, tmp_path):
    operator_bundle = _write_bundle(tmp_path / "operator.pem", "operator")
    monkeypatch.setenv("SSL_CERT_FILE", str(operator_bundle))
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", _first_cert_block)

    ssl_config.bootstrap_trust_store()

    assert ssl_config.os.environ["SSL_CERT_FILE"] == str(operator_bundle)


def test_bootstrap_is_noop_when_verification_is_disabled(monkeypatch):
    monkeypatch.setenv("JIUWENSWARM_SSL_VERIFY", "false")
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", _first_cert_block)

    assert ssl_config.bootstrap_trust_store() is None
    assert "SSL_CERT_FILE" not in ssl_config.os.environ


def test_merged_bundle_is_loadable_by_ssl(monkeypatch, tmp_path):
    monkeypatch.setenv("JIUWENSWARM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ssl_config, "_os_extra_pem_text", _first_cert_block)

    context = ssl.create_default_context(cafile=ssl_config.get_ca_bundle())

    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ROOT store only")
def test_windows_root_store_yields_pem_blocks():
    blocks = ssl_config._windows_root_certificates()

    assert blocks
    assert all(ssl_config._PEM_CERT_MARKER in block.decode("ascii") for block in blocks[:5])


