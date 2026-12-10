# coding: utf-8
"""Test configuration: put the package parent on ``sys.path`` and isolate state.

The package directory is ``remote-ops`` because the plugin contract requires a
kebab-case package name, which is also what the harness uses as the canonical
module name. A dash is not a valid Python identifier, so the tests import the
package through ``importlib`` and alias it as ``remote_ops``. Relative imports
inside the package behave exactly as they do under the harness loader.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

EXTENSIONS_ROOT = Path(__file__).resolve().parents[2]
if str(EXTENSIONS_ROOT) not in sys.path:
    sys.path.insert(0, str(EXTENSIONS_ROOT))

if "remote_ops" not in sys.modules:
    sys.modules["remote_ops"] = importlib.import_module("remote-ops")

from remote_ops.core.service import reset_service  # noqa: E402


@pytest.fixture()
def state_dir(tmp_path, monkeypatch):
    """Point the inventory at a temp directory and reset the cached service."""
    target = tmp_path / "remote_ops_state"
    monkeypatch.setenv("JIUWENSWARM_REMOTE_OPS_DIR", str(target))
    reset_service()
    try:
        yield target
    finally:
        reset_service()


@pytest.fixture()
def inventory(state_dir):
    """An empty inventory rooted in the isolated state directory."""
    from remote_ops.core.inventory import Inventory

    return Inventory().load()
