# coding: utf-8
"""Test configuration for the settings package.

The package is imported as ``remote_ops_ui`` so relative imports behave exactly as
they do under the system plugin loader.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))


@pytest.fixture()
def state_dir(tmp_path, monkeypatch):
    """Point the inventory at a temp directory."""
    target = tmp_path / "remote_ops_state"
    monkeypatch.setenv("JIUWENSWARM_REMOTE_OPS_DIR", str(target))
    return target
