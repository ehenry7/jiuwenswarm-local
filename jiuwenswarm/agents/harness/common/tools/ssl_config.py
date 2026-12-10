# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Shared SSL verification configuration for HTTP tools."""

from __future__ import annotations

import hashlib
import os
import ssl
import sys
from pathlib import Path

CA_BUNDLE_ENV = "JIUWENSWARM_CA_BUNDLE"
_CA_BUNDLE_FILENAME = "trusted-ca-bundle.pem"
_FINGERPRINT_SUFFIX = ".sha256"
_DOWNSTREAM_BUNDLE_ENVS = ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")
# System CA files used by Debian/RHEL/Alpine and macOS respectively.
_SYSTEM_CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/cert.pem",
)
_PEM_CERT_MARKER = "-----BEGIN CERTIFICATE-----"
_resolved_bundle: str | None = None
_bundle_resolved = False


def _env_bool(key: str, default: bool = True) -> bool:
    raw = os.environ.get(key, "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return default


def get_ssl_verify() -> bool:
    """Return whether SSL certificate verification is enabled."""
    return _env_bool("JIUWENSWARM_SSL_VERIFY", default=True)


def get_requests_verify() -> bool:
    """Return the verify kwarg value for requests calls."""
    return get_ssl_verify()


def get_insecure_ssl_context() -> ssl.SSLContext:
    """Return an SSL context that skips certificate verification."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _explicit_bundle() -> str | None:
    """Return a user/administrator configured bundle that exists on disk."""
    for key in (CA_BUNDLE_ENV, "SSL_CERT_FILE", *_DOWNSTREAM_BUNDLE_ENVS):
        value = os.environ.get(key, "").strip()
        if value and Path(value).expanduser().is_file():
            return value
    return None


def _bundle_cache_dir() -> Path:
    data_dir = os.environ.get("JIUWENSWARM_DATA_DIR", "").strip()
    root = Path(data_dir).expanduser() if data_dir else Path.home() / ".jiuwenswarm"
    return root / "config" / "ca"


def _certifi_bundle_text() -> str | None:
    try:
        import certifi
    except ImportError:  # pragma: no cover - certifi ships with httpx/requests
        return None
    try:
        return Path(certifi.where()).read_text(encoding="utf-8")
    except OSError:  # pragma: no cover - unreadable provider bundle
        return None


def _windows_root_certificates() -> list[bytes]:
    """Return trusted roots from the Windows ``ROOT`` store as PEM blobs."""
    try:
        entries = ssl.enum_certificates("ROOT") or []
    except (AttributeError, OSError):  # pragma: no cover - non-Windows
        return []
    certificates: list[bytes] = []
    for raw, encoding, _trust in entries:
        try:
            if encoding == "x509_asn":
                certificates.append(ssl.DER_cert_to_PEM_cert(raw).encode("ascii"))
            elif encoding == "pem":
                certificates.append(raw)
        except (ValueError, TypeError):  # pragma: no cover - malformed entry
            continue
    return certificates


def _system_bundle_text() -> str | None:
    """Return the OS trust bundle on POSIX so IT-installed roots stay usable."""
    for candidate in _SYSTEM_CA_FILES:
        path = Path(candidate)
        try:
            if path.is_file():
                return path.read_text(encoding="utf-8", errors="ignore")
        except OSError:  # pragma: no cover - unreadable system store
            continue
    return None


def _os_extra_pem_text() -> str:
    """Return PEM blocks that the OS trusts but ``certifi`` does not."""
    if sys.platform == "win32":
        return "\n".join(
            blob.decode("ascii", "ignore") for blob in _windows_root_certificates()
        )
    return _system_bundle_text() or ""


def _merge_bundle_text() -> str | None:
    """Merge certifi with the OS trust store; ``None`` when nothing to add."""
    certifi_text = _certifi_bundle_text() or ""
    extra_text = _os_extra_pem_text()
    if _PEM_CERT_MARKER not in extra_text:
        # Nothing beyond certifi: keep the default verification path.
        return None
    if _PEM_CERT_MARKER in certifi_text:
        return f"{certifi_text.rstrip()}\n{extra_text.strip()}\n"
    return f"{extra_text.strip()}\n"


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_ca_bundle() -> str | None:
    """Return a CA bundle path that adds OS-trusted roots to certifi.

    Corporate TLS interception proxies replace the upstream certificate with one
    signed by an internal root that only exists in the OS store. ``httpx`` and
    ``requests`` verify against ``certifi`` alone, so every Hub call fails with
    ``self-signed certificate in certificate chain``. Returning a merged bundle
    keeps verification enabled while trusting the OS-approved roots.

    Returns ``None`` when the platform store adds nothing (callers then fall
    back to the default ``certifi`` verification).
    """
    global _bundle_resolved, _resolved_bundle
    if _bundle_resolved:
        return _resolved_bundle

    explicit = _explicit_bundle()
    if explicit:
        _resolved_bundle = explicit
        _bundle_resolved = True
        return _resolved_bundle

    try:
        merged = _merge_bundle_text()
        if merged is None:
            _bundle_resolved = True
            return None
        digest = _fingerprint(merged)
        cache_dir = _bundle_cache_dir()
        bundle_path = cache_dir / _CA_BUNDLE_FILENAME
        digest_path = bundle_path.with_name(bundle_path.name + _FINGERPRINT_SUFFIX)
        try:
            cached_digest = digest_path.read_text(encoding="utf-8").strip()
        except OSError:
            cached_digest = ""
        if cached_digest != digest or not bundle_path.is_file():
            cache_dir.mkdir(parents=True, exist_ok=True)
            bundle_path.write_text(merged, encoding="utf-8")
            digest_path.write_text(digest, encoding="utf-8")
        _resolved_bundle = str(bundle_path)
    except OSError:  # pragma: no cover - read-only data directory
        _resolved_bundle = None
    _bundle_resolved = True
    return _resolved_bundle


def bootstrap_trust_store() -> str | None:
    """Expose the merged bundle to every HTTP client the process creates.

    ``httpx`` honours ``SSL_CERT_FILE`` while ``trust_env`` is in effect and
    ``requests`` honours ``REQUESTS_CA_BUNDLE``/``CURL_CA_BUNDLE``, so one call
    at service start makes every downstream client trust the corporate roots
    without weakening verification.
    """
    if not get_ssl_verify():
        return None
    bundle = get_ca_bundle()
    if not bundle:
        return None
    os.environ.setdefault("SSL_CERT_FILE", bundle)
    for key in _DOWNSTREAM_BUNDLE_ENVS:
        os.environ.setdefault(key, bundle)
    return bundle
