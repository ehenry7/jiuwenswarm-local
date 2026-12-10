# coding: utf-8
"""Recognition of remote hosts inside shell commands.

A session that reaches a second machine with ``ssh`` or ``rsync`` is doing real
work there, and the user expects that machine to appear in the targets list.
Registration is therefore automatic: the command text is parsed, the host is
recorded as ``observed`` and never steals the session binding.

Only the parts of the command line that are needed to identify a host are
interpreted. Nothing is executed, nothing is resolved through DNS, and an
unparsable command simply yields no observations.
"""

from __future__ import annotations

import logging
import re
import shlex
from dataclasses import dataclass

from .errors import InvalidReference
from .inventory import Inventory
from .reference import HostRef, parse_reference
from .target import RemoteTarget

logger = logging.getLogger(__name__)

#: Commands whose arguments may name a remote host.
REMOTE_COMMANDS = frozenset({"ssh", "scp", "sftp", "rsync"})

#: ``ssh`` short options that consume the following token (or the rest of the cluster).
SSH_SHORT_WITH_ARG = frozenset("BbcDEeFIiJLlmOopQRSWw")

#: ``ssh`` long options that consume the following token.
SSH_LONG_WITH_ARG = frozenset(
    {
        "--port",
        "--identity",
        "--login",
        "--option",
        "--jump",
        "--bind-address",
        "--cipher",
        "--escape",
        "--config",
        "--macro",
        "--ctl-cmd",
        "--control-path",
        "--local-forward",
        "--remote-forward",
        "--dynamic-forward",
        "--tunnel",
    }
)

#: ``scp``/``sftp`` short options that consume the following token.
COPY_SHORT_WITH_ARG = frozenset("PciFJloS")

#: ``rsync`` short options that consume the following token.
RSYNC_SHORT_WITH_ARG = frozenset("efT")

#: A Windows drive prefix must not be mistaken for a ``host:path`` operand.
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")

#: Operands containing shell variables or placeholders cannot be resolved.
_UNRESOLVED = re.compile(r"[$%{]")


@dataclass(frozen=True)
class ObservedHost:
    """A host named by a command, with the tool that named it."""

    ref: HostRef
    source: str


def _walk(
    tokens: list[str],
    *,
    with_arg: frozenset[str],
    long_with_arg: frozenset[str],
) -> tuple[list[str], list[tuple[str, str | None]]]:
    """Split ``tokens`` into positional arguments and options.

    Options are returned as ``(name, value)`` pairs with short names bare
    (``"p"``) and long names as written (``"--port"``). Values are ``None`` for
    flags. Parsing stops at ``--``.
    """
    positionals: list[str] = []
    options: list[tuple[str, str | None]] = []
    index = 0
    count = len(tokens)
    while index < count:
        token = tokens[index]
        index += 1
        if token == "--":
            positionals.extend(tokens[index:])
            break
        if token.startswith("--"):
            name, sep, inline = token.partition("=")
            if sep:
                options.append((name, inline))
            elif name in long_with_arg:
                value = tokens[index] if index < count else None
                index += 1
                options.append((name, value))
            else:
                options.append((name, None))
            continue
        if token.startswith("-") and len(token) > 1:
            chars = token[1:]
            position = 0
            while position < len(chars):
                char = chars[position]
                if char in with_arg:
                    rest = chars[position + 1 :]
                    if rest:
                        options.append((char, rest))
                    else:
                        value = tokens[index] if index < count else None
                        index += 1
                        options.append((char, value))
                    position = len(chars)
                    continue
                options.append((char, None))
                position += 1
            continue
        positionals.append(token)
    return positionals, options


def _value(options: list[tuple[str, str | None]], names: set[str]) -> str | None:
    """Return the last value given for any of ``names``."""
    found = None
    for name, value in options:
        if name in names and value:
            found = value
    return found


def _port(text: str | None, default: int = 22) -> int:
    """Parse a port option, falling back to ``default``."""
    if not text:
        return default
    try:
        value = int(text.strip())
    except ValueError:
        return default
    return value if 1 <= value <= 65535 else default


def _clean_operand(text: str) -> str | None:
    """Return ``text`` when it can plausibly name a host, else ``None``."""
    if not text or _UNRESOLVED.search(text):
        return None
    if _WINDOWS_DRIVE.match(text):
        return None
    return text


def _operand_refs(operands: list[str], *, port: int, user: str | None) -> list[HostRef]:
    """Turn every ``host:path`` operand into a reference, skipping local paths."""
    found: list[HostRef] = []
    for operand in operands:
        candidate = _clean_operand(operand)
        if candidate is None or ":" not in candidate:
            continue
        if "://" in candidate:
            continue
        host_part = candidate.partition(":")[0]
        if not host_part or host_part in {"file"}:
            continue
        if len(host_part) == 1 and host_part.isalpha():
            # ``C:\path`` reached us with the separators eaten by the shell
            # lexer; a single letter is a drive, never a host name.
            continue
        try:
            found.append(parse_reference(host_part, default_port=port, user=user))
        except InvalidReference:
            continue
    return found


def parse_ssh(tokens: list[str], *, user: str | None = None) -> HostRef | None:
    """Parse the arguments of an ``ssh`` invocation."""
    positionals, options = _walk(tokens, with_arg=SSH_SHORT_WITH_ARG, long_with_arg=SSH_LONG_WITH_ARG)
    if not positionals:
        return None
    target = _clean_operand(positionals[0])
    if target is None:
        return None
    port = _port(_value(options, {"p", "--port"}))
    login = _value(options, {"l", "--login"}) or user
    try:
        return parse_reference(target, default_port=port, user=login)
    except InvalidReference:
        return None


def parse_copy(tokens: list[str], *, user: str | None = None) -> list[HostRef]:
    """Parse the operands of ``scp``/``sftp``; every ``host:path`` operand counts."""
    positionals, options = _walk(tokens, with_arg=COPY_SHORT_WITH_ARG, long_with_arg=frozenset({"--port"}))
    port = _port(_value(options, {"P", "--port"}))
    return _operand_refs(positionals, port=port, user=user)


def parse_rsync(tokens: list[str], *, user: str | None = None) -> list[HostRef]:
    """Parse the operands of ``rsync``, honouring ``-e``/``--rsh`` and ``--port``."""
    positionals, options = _walk(
        tokens,
        with_arg=RSYNC_SHORT_WITH_ARG,
        long_with_arg=frozenset({"--rsh", "--port", "--exclude", "--include", "--filter"}),
    )
    port = _port(_value(options, {"--port"}))
    remote_shell = _value(options, {"e", "--rsh"})
    if remote_shell:
        try:
            shell_tokens = shlex.split(remote_shell)
        except ValueError:
            shell_tokens = remote_shell.split()
        if shell_tokens:
            shell_tokens = shell_tokens[1:] if shell_tokens[0].endswith("ssh") else shell_tokens
            shell_positionals, shell_options = _walk(
                shell_tokens,
                with_arg=SSH_SHORT_WITH_ARG,
                long_with_arg=SSH_LONG_WITH_ARG,
            )
            del shell_positionals
            port = _port(_value(shell_options, {"p", "--port"}), port)
    return _operand_refs(positionals, port=port, user=user)


def recognize(command: str, *, user: str | None = None) -> list[ObservedHost]:
    """Return the remote hosts a command names, in first-seen order."""
    text = (command or "").strip()
    if not text:
        return []
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError:
        return []
    if not tokens:
        return []

    name = tokens[0].rsplit("/", 1)[-1]
    if name not in REMOTE_COMMANDS:
        return []
    arguments = tokens[1:]

    refs: list[HostRef] = []
    if name == "ssh":
        ref = parse_ssh(arguments, user=user)
        refs = [ref] if ref is not None else []
    elif name in ("scp", "sftp"):
        refs = parse_copy(arguments, user=user)
    else:
        refs = parse_rsync(arguments, user=user)

    unique: list[ObservedHost] = []
    seen: set[str] = set()
    for ref in refs:
        if ref.endpoint in seen:
            continue
        seen.add(ref.endpoint)
        unique.append(ObservedHost(ref=ref, source=name))
    return unique


def observe_hosts(inventory: Inventory, command: str, *, user: str | None = None) -> list[str]:
    """Record every host named by ``command`` as an observed target.

    Returns:
        The inventory keys that were newly added. Existing records are only
        refreshed, so a bound target is never downgraded to ``observed``.
    """
    try:
        found = recognize(command, user=user)
    except Exception as exc:  # noqa: BLE001 - observation must never break a command
        logger.debug("remote_ops: cannot parse hosts from command: %s", exc)
        return []
    added: list[str] = []
    for item in found:
        key = item.ref.endpoint
        try:
            if inventory.get(key) is not None:
                inventory.observe(RemoteTarget(user=item.ref.user, host=item.ref.host, port=item.ref.port))
                continue
            inventory.observe(
                RemoteTarget(
                    user=item.ref.user,
                    host=item.ref.host,
                    port=item.ref.port,
                    remote_root=".",
                    via="command",
                )
            )
            added.append(key)
        except (TypeError, ValueError) as exc:
            logger.debug("remote_ops: cannot record observed host %s: %s", key, exc)
    return added
