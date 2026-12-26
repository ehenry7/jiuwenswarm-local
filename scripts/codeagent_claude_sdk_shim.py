#!/usr/bin/env python
# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Install, inspect, verify or remove the CodeAgent-backed ``claude_agent_sdk``.

JiuwenSwarm's Claude Code harness imports ``claude_agent_sdk``. CodeAgent CLI is
a Claude-Code-compatible agent, but it speaks ACP rather than the SDK's
stream-json transport, and it rejects the Anthropic SDK version gate. This
script installs a shim package that provides the SDK imports and runs turns over
``codeagent --acp``.

Safety rules:

* A real ``claude-agent-sdk`` installation is never overwritten; ``install``
  reports it and exits 3.
* The shim carries a marker module, and ``uninstall`` deletes a package only
  when that marker is present.

Usage:
    python scripts/codeagent_claude_sdk_shim.py install
    python scripts/codeagent_claude_sdk_shim.py status
    python scripts/codeagent_claude_sdk_shim.py verify
    python scripts/codeagent_claude_sdk_shim.py uninstall

The default target is the running interpreter's ``site-packages``; pass
``--target`` to stage it elsewhere.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import site
import sys
import sysconfig
import time
from pathlib import Path

PACKAGE_NAME = "claude_agent_sdk"
STATE_FILE_NAME = "codeagent-claude-sdk-shim.json"
MARKER_FILE_NAME = "_shim.py"
SHIM_ID = "jiuwenswarm.codeagent.claude-sdk-shim"
SOURCE_ROOT = Path(__file__).resolve().parent.parent / "jiuwenswarm" / "resources" / "acp_claude_sdk_shim"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 3


def default_target() -> Path:
    """Return the running interpreter's site-packages directory."""
    purelib = sysconfig.get_paths().get("purelib")
    if purelib:
        return Path(purelib)
    candidates = [Path(p) for p in site.getsitepackages()] if hasattr(site, "getsitepackages") else []
    if candidates:
        return candidates[0]
    return Path(sys.prefix) / "Lib" / "site-packages"


def installed_package_dir() -> Path | None:
    """Return the directory ``claude_agent_sdk`` resolves to, if importable."""
    try:
        spec = importlib.util.find_spec(PACKAGE_NAME)
    except (ImportError, ValueError):
        return None
    if spec is None:
        return None
    if spec.submodule_search_locations:
        return Path(list(spec.submodule_search_locations)[0])
    return Path(spec.origin).parent if spec.origin else None


def is_shim(package_dir: Path | None) -> bool:
    """Return whether ``package_dir`` is a JiuwenSwarm shim install."""
    if package_dir is None:
        return False
    marker = package_dir / MARKER_FILE_NAME
    if not marker.is_file():
        return False
    try:
        return SHIM_ID in marker.read_text(encoding="utf-8")
    except OSError:
        return False


def state_path(target: Path) -> Path:
    return target / STATE_FILE_NAME


def read_state(target: Path) -> dict[str, object] | None:
    path = state_path(target)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def copy_package(source: Path, destination: Path) -> None:
    """Copy the shim package tree, dropping bytecode caches."""
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        dirs_exist_ok=True,
    )


def _real_package_in(target: Path) -> Path | None:
    """Return the destination package path when a real SDK occupies it."""
    destination = target / PACKAGE_NAME
    if destination.is_dir() and not is_shim(destination):
        return destination
    return None


def command_install(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve() if args.target else default_target()
    source = SOURCE_ROOT / PACKAGE_NAME
    if not (source / "__init__.py").is_file():
        print(f"error: shim source missing at {source}", file=sys.stderr)
        return EXIT_FAILED

    destination = target / PACKAGE_NAME
    real_here = _real_package_in(target)
    existing = installed_package_dir() if args.target is None else None

    if real_here is not None or (existing is not None and not is_shim(existing)):
        occupied = real_here or existing
        if not args.replace:
            print(f"claude_agent_sdk is already installed at {occupied}")
            print("refusing to overwrite a real SDK; nothing was changed")
            print("pass --replace to move it aside and install the shim (uninstall restores it)")
            return EXIT_REFUSED
        backup = destination.with_name(f"{PACKAGE_NAME}.real-backup")
        if backup.exists():
            shutil.rmtree(backup)
        shutil.move(str(destination), str(backup))
        print(f"moved the real SDK aside to {backup}")

    elif is_shim(destination) and not args.force:
        print(f"shim already installed at {destination}; nothing to do")
        print("pass --force to reinstall it")
        return EXIT_OK

    copy_package(source, destination)
    backup = destination.with_name(f"{PACKAGE_NAME}.real-backup")
    state = {
        "shim": SHIM_ID,
        "version": args.version or _shim_version(source),
        "package": str(destination),
        "source": str(source),
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "interpreter": sys.executable,
        "cli_path": args.cli_path or "",
        "real_sdk_backup": str(backup) if backup.is_dir() else "",
    }
    state_path(target).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"installed shim claude_agent_sdk -> {destination}")
    print(f"state written to {state_path(target)}")
    print("restart JiuwenSwarm so the new module is imported")
    return EXIT_OK


def _shim_version(source: Path) -> str:
    marker = source / MARKER_FILE_NAME
    try:
        for line in marker.read_text(encoding="utf-8").splitlines():
            if line.startswith("SHIM_VERSION"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return "unknown"


def command_uninstall(args: argparse.Namespace) -> int:
    targets: list[Path] = []
    if args.target is None:
        resolved = installed_package_dir()
        if resolved is not None:
            targets.append(resolved)
    if args.target:
        candidate = Path(args.target).resolve() / PACKAGE_NAME
        if candidate not in targets:
            targets.append(candidate)
    else:
        candidate = default_target() / PACKAGE_NAME
        if candidate not in targets:
            targets.append(candidate)

    removed = 0
    refused = 0
    for package_dir in targets:
        if not package_dir.is_dir():
            continue
        if not is_shim(package_dir):
            print(f"refusing to remove {package_dir}: not a JiuwenSwarm shim")
            refused += 1
            continue
        shutil.rmtree(package_dir)
        print(f"removed shim package {package_dir}")
        removed += 1
        state_file = state_path(package_dir.parent)
        state = read_state(package_dir.parent)
        if state_file.is_file():
            state_file.unlink()
            print(f"removed state file {state_file}")
        raw_backup = str((state or {}).get("real_sdk_backup") or "").strip()
        if raw_backup:
            backup = Path(raw_backup)
            if backup.is_dir():
                shutil.move(str(backup), str(package_dir))
                print(f"restored the real SDK from {backup}")

    if removed == 0 and refused == 0:
        print("no shim installation found; nothing to do")
        return EXIT_OK
    if removed == 0:
        return EXIT_REFUSED
    print("restart JiuwenSwarm so the module disappears from imports")
    return EXIT_OK


def command_status(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve() if args.target else default_target()
    resolved = installed_package_dir()
    if resolved is None:
        print(f"claude_agent_sdk: not installed (target {target})")
    elif is_shim(resolved):
        print(f"claude_agent_sdk: JiuwenSwarm shim at {resolved}")
    else:
        print(f"claude_agent_sdk: real SDK at {resolved}")
    state = read_state(target)
    if state is not None:
        print(f"state file: {state_path(target)} (installed {state.get('installed_at')})")
        if state.get("real_sdk_backup"):
            print(f"real SDK backup: {state['real_sdk_backup']}")
    print(f"shim source: {SOURCE_ROOT}")
    if args.cli_path:
        print(f"cli path: {args.cli_path}")
    return EXIT_OK


async def _verify_async(cli_path: str | None) -> int:
    import tempfile

    import claude_agent_sdk as sdk

    if not str(getattr(sdk, "SHIM_ID", "")) == SHIM_ID:
        print("error: the imported claude_agent_sdk is not the JiuwenSwarm shim", file=sys.stderr)
        return EXIT_FAILED

    options = sdk.ClaudeAgentOptions(
        cli_path=cli_path or None,
        cwd=tempfile.mkdtemp(prefix="codeagent-shim-verify-"),
        permission_mode="plan",
    )
    client = sdk.ClaudeSDKClient(options=options)
    await client.connect()
    try:
        info = await client.get_server_info()
        models = info.get("models") or []
        print(f"session: {info.get('sessionId') or '(none)'}")
        print(f"models: {len(models)}")
        for model in models:
            print(f"  - {model.get('value')} ({model.get('displayName') or 'unnamed'})")
    finally:
        await client.disconnect()
    return EXIT_OK


def command_verify(args: argparse.Namespace) -> int:
    import asyncio

    try:
        return asyncio.run(_verify_async(args.cli_path))
    except Exception as exc:  # noqa: BLE001 - surfaced to the operator
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FAILED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install or remove the CodeAgent-backed claude_agent_sdk shim.",
    )
    parser.add_argument("--target", help="site-packages directory to install into (default: current interpreter)")
    parser.add_argument("--cli-path", help="CodeAgent executable; defaults to PATH and %ProgramFiles%\\CodeAgentCLI")
    parser.add_argument("--version", help="version string recorded in the state file")
    subparsers = parser.add_subparsers(dest="command")

    install = subparsers.add_parser("install", help="install the shim when no SDK is present")
    install.add_argument("--force", action="store_true", help="reinstall even when the shim is present")
    install.add_argument(
        "--replace",
        action="store_true",
        help="move a real SDK aside and take its place; uninstall restores it",
    )
    install.set_defaults(handler=command_install)

    uninstall = subparsers.add_parser("uninstall", help="remove the shim, refusing to touch a real SDK")
    uninstall.set_defaults(handler=command_uninstall)

    status = subparsers.add_parser("status", help="report which claude_agent_sdk is installed")
    status.set_defaults(handler=command_status)

    verify = subparsers.add_parser("verify", help="open an ACP session and read the model catalog")
    verify.set_defaults(handler=command_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "handler", None) is None:
        args = parser.parse_args([*(argv or []), "install"])
    try:
        return int(args.handler(args))
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
