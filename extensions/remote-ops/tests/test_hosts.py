# coding: utf-8
"""Recognising hosts named in shell commands."""

from __future__ import annotations

from support import SESSION_ID, bind_session

from remote_ops.core.hosts import observe_hosts, parse_copy, parse_ssh, recognize


def single(command: str):
    found = recognize(command)
    assert len(found) == 1, found
    return found[0]


def test_plain_ssh_target():
    host = single("ssh deploy@10.0.0.5")
    assert host.ref.user == "deploy"
    assert host.ref.host == "10.0.0.5"
    assert host.ref.port == 22
    assert host.source == "ssh"


def test_port_option_is_honoured():
    assert single("ssh -p 2222 deploy@host").ref.port == 2222
    assert single("ssh deploy@host:2200").ref.port == 2200


def test_login_and_identity_options():
    assert single("ssh -l admin host").ref.user == "admin"
    assert single("ssh -i ~/.ssh/id_ed25519 -o StrictHostKeyChecking=no deploy@host").ref.user == "deploy"


def test_jump_host_option_does_not_become_the_target():
    host = single("ssh -J jump@bastion deploy@target")
    assert host.ref.host == "target"
    assert host.ref.user == "deploy"


def test_remote_command_after_the_target_is_ignored():
    host = single("ssh deploy@host uptime -p")
    assert host.ref.host == "host"


def test_scp_operand_and_port():
    hosts = recognize("scp -P 2200 ./build.tar deploy@host:/srv/app")
    assert [item.ref.endpoint for item in hosts] == ["deploy@host:2200"]


def test_scp_local_windows_path_is_not_a_host():
    assert recognize("scp build.tar C:\\temp\\build.tar") == []


def test_scp_with_two_remote_operands_is_deduplicated():
    hosts = recognize("scp deploy@host:/a deploy@host:/b")
    assert len(hosts) == 1


def test_rsync_rsh_port_and_operand():
    host = single('rsync -av -e "ssh -p 2222" src/ deploy@host:/srv/app')
    assert host.ref.port == 2222
    assert host.ref.host == "host"


def test_rsync_port_option():
    assert single("rsync --port 2200 src/ host:/srv").ref.port == 2200


def test_rsync_local_destination_is_ignored():
    hosts = recognize("rsync -av deploy@host:/srv/app ./mirror")
    assert [item.ref.endpoint for item in hosts] == ["deploy@host:22"]
    assert recognize("rsync -av ./local /tmp/other") == []


def test_unrelated_commands_are_ignored():
    assert recognize("ls -la") == []
    assert recognize("ssh-add -l") == []
    assert recognize("git clone git@github.com:org/repo.git") == []
    assert recognize("") == []


def test_unresolved_tokens_are_ignored():
    assert recognize("ssh $HOST") == []
    assert recognize("ssh %h") == []


def test_urls_are_not_hosts():
    assert parse_copy(["https://example.com/x", "y"]) == []


def test_parse_ssh_returns_none_without_a_target():
    assert parse_ssh(["-v"]) is None


def test_observe_hosts_adds_an_observed_target(inventory):
    added = observe_hosts(inventory, "ssh -p 2222 deploy@10.0.0.7")
    assert added == ["deploy@10.0.0.7:2222"]
    target = inventory.get("deploy@10.0.0.7:2222")
    assert target.status == "observed"
    assert target.via == "command"
    assert target.remote_root == "."


def test_observe_hosts_does_not_touch_a_bound_target(state_dir):
    rail, factory, service = bind_session(state_dir)
    bound_key = service.binding(SESSION_ID).key

    added = observe_hosts(service.inventory, "ssh deploy@10.0.0.5")

    assert added == []
    assert service.binding(SESSION_ID).key == bound_key
    assert service.binding(SESSION_ID).status == "bound"


def test_observe_hosts_is_idempotent(inventory):
    assert observe_hosts(inventory, "ssh deploy@h") == ["deploy@h:22"]
    assert observe_hosts(inventory, "ssh deploy@h") == []
    assert len(inventory.targets()) == 1
