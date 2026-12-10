# coding: utf-8
"""Service behaviour: connection, probe, workdir resolution, cwd tracking."""

from __future__ import annotations

import asyncio

import pytest
from fakes import FakeFactory

from remote_ops.core.errors import ConnectionFailed, NotBound
from remote_ops.core.inventory import Inventory
from remote_ops.core.service import RemoteOpsService
from remote_ops.core.target import RemoteTarget
from remote_ops.core.transport import ExecResult


def make_target(**overrides) -> RemoteTarget:
    payload = {"user": "deploy", "host": "10.0.0.5", "remote_root": "/srv/app"}
    payload.update(overrides)
    return RemoteTarget(**payload)


def build(tmp_path, factory, target=None) -> RemoteOpsService:
    inventory = Inventory(tmp_path / "remote_targets.json").load()
    return RemoteOpsService(inventory=inventory, transport_factory=factory)


def test_connect_binds_and_registers(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)

    diagnostics = asyncio.run(service.connect(make_target(), session_id="s1"))

    assert diagnostics["root"] == "/srv/app"
    assert diagnostics["root_exists"] is True
    assert diagnostics["capabilities"]["os"] == "Linux"
    assert service.binding("s1") is not None
    assert service.inventory.get("deploy@10.0.0.5:22") is not None


def test_connect_reports_a_missing_root(tmp_path):
    factory = FakeFactory(handler=lambda command, cwd: ExecResult(exit_status=1, pwd=cwd))
    service = build(tmp_path, factory)

    diagnostics = asyncio.run(service.connect(make_target(), session_id="s1"))

    assert diagnostics["root_exists"] is False


def test_connect_expands_home_root(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)

    diagnostics = asyncio.run(service.connect(make_target(remote_root="~/app"), session_id="s1"))

    assert diagnostics["root"] == "/home/deploy/app"
    assert service.current_cwd("s1", service.binding("s1")) == "/home/deploy/app"


def test_connect_uses_provided_password(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)

    asyncio.run(service.connect(make_target(), session_id="s1", password="s3cret"))

    assert factory.last.password == "s3cret"


def test_transport_is_reused_per_target(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)
    target = make_target()

    service.transport_for(target)
    service.transport_for(target)

    assert len(factory.created) == 1


def test_run_requires_a_binding(tmp_path):
    service = build(tmp_path, FakeFactory())

    with pytest.raises(NotBound):
        asyncio.run(service.run("unbound", "ls"))


def test_run_uses_remote_root_as_default_cwd(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)
    asyncio.run(service.connect(make_target(), session_id="s1"))

    asyncio.run(service.run("s1", "ls"))

    assert factory.last.calls[-1]["cwd"] == "/srv/app"


def test_run_resolves_relative_workdir(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)
    asyncio.run(service.connect(make_target(), session_id="s1"))

    asyncio.run(service.run("s1", "ls", workdir="src/pkg"))

    assert factory.last.calls[-1]["cwd"] == "/srv/app/src/pkg"


def test_run_accepts_absolute_workdir(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)
    asyncio.run(service.connect(make_target(), session_id="s1"))

    asyncio.run(service.run("s1", "ls", workdir="/var/log"))

    assert factory.last.calls[-1]["cwd"] == "/var/log"


def test_run_tracks_cwd_across_calls(tmp_path):
    factory = FakeFactory(handler=lambda command, cwd: ExecResult(exit_status=0, pwd="/srv/app/sub"))
    service = build(tmp_path, factory)
    asyncio.run(service.connect(make_target(), session_id="s1"))

    asyncio.run(service.run("s1", "cd sub"))
    asyncio.run(service.run("s1", "ls"))

    assert factory.last.calls[-1]["cwd"] == "/srv/app/sub"


def test_run_passes_timeout_and_env(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)
    asyncio.run(service.connect(make_target(), session_id="s1"))

    asyncio.run(service.run("s1", "make", timeout=12.5, env={"MODE": "fast"}))

    call = factory.last.calls[-1]
    assert call["timeout"] == 12.5
    assert call["env"] == {"MODE": "fast"}


def test_close_releases_transports(tmp_path):
    factory = FakeFactory()
    service = build(tmp_path, factory)
    asyncio.run(service.connect(make_target(), session_id="s1"))

    asyncio.run(service.aclose())

    assert factory.last.closed is True


def test_probe_failure_closes_the_transport(tmp_path):
    class BrokenProbe(FakeFactory):
        def __call__(self, target, password=None):
            transport = super().__call__(target, password)

            async def boom():
                raise ConnectionFailed("probe died")

            transport.probe = boom
            return transport

    factory = BrokenProbe()
    service = build(tmp_path, factory)

    with pytest.raises(ConnectionFailed):
        asyncio.run(service.connect(make_target(), session_id="s1"))

    assert factory.last.closed is True
    assert service.inventory.get("deploy@10.0.0.5:22") is None
