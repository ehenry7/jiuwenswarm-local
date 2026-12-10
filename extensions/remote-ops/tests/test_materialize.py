# coding: utf-8
"""Staging directory lifecycle."""

from __future__ import annotations

import asyncio
import os
import time

from fakes import FakeTransport

from remote_ops.core import materialize as staging
from remote_ops.core.target import RemoteTarget


def make_transport(files):
    return FakeTransport(RemoteTarget(user="deploy", host="h"), files=files)


def test_materialize_writes_into_the_staging_directory():
    transport = make_transport({"/srv/app/logo.png": b"PNGDATA"})
    local = asyncio.run(staging.materialize(transport, "/srv/app/logo.png"))

    try:
        assert local.exists()
        assert local.read_bytes() == b"PNGDATA"
        assert local.name.endswith("logo.png")
        assert staging.temp_root() in local.parents
    finally:
        staging.discard([str(local)])


def test_discard_removes_files_and_ignores_missing():
    transport = make_transport({"/srv/app/a.txt": b"a"})
    local = asyncio.run(staging.materialize(transport, "/srv/app/a.txt"))

    assert staging.discard([str(local)]) == []
    assert not local.exists()
    assert staging.discard([str(local)]) == []


def test_sweep_stale_removes_old_files_only():
    transport = make_transport({"/srv/app/old.txt": b"old", "/srv/app/new.txt": b"new"})
    old = asyncio.run(staging.materialize(transport, "/srv/app/old.txt"))
    new = asyncio.run(staging.materialize(transport, "/srv/app/new.txt"))
    past = time.time() - staging.MAX_STAGE_AGE - 60
    os.utime(old, (past, past))

    removed = staging.sweep_stale()

    assert removed >= 1
    assert not old.exists()
    assert new.exists()
    staging.discard([str(new)])


def test_sweep_removes_the_whole_directory():
    transport = make_transport({"/srv/app/a.txt": b"a"})
    local = asyncio.run(staging.materialize(transport, "/srv/app/a.txt"))

    assert staging.sweep() == 1
    assert not local.exists()


def test_staging_directory_is_per_process():
    assert str(os.getpid()) in staging.temp_root().name
