#!/usr/bin/env python3
"""Pre-commit gate for Code Consultant.

The app already separates fact from opinion: the repository and the static
analysis tools produce facts, the model only judges them, and the app then
re-checks each finding against the filesystem. This script turns that same
material into an exit code, so a `pre-commit` hook can refuse a change the app
could not substantiate.

What blocks a commit:

* the verdict is ``block`` **and** at least one ``high`` finding was located on
  disk at the claimed line — anything the app could not locate is an opinion,
  and an opinion may not fail a commit;
* a changed Python file does not compile (deterministic, no model involved).

What this gate deliberately does not do: it never edits the index, never runs a
formatter, and never talks to the network beyond the local gateway.

Exit codes
    0   allow (review passed, was skipped, or the block was overridden)
    1   blocked
    2   could not verify and ``--strict`` was requested

Usage
    python gate.py                       # review the staged change
    python gate.py --install             # write .git/hooks/pre-commit
    python gate.py --uninstall           # remove that hook again
    python gate.py --print-hook          # show the hook without writing it
    python gate.py --json                # machine-readable verdict
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
APP_ROOT = SCRIPTS_DIR.parent
HOOK_MARKER = "# code-consultant gate"
# The gateway serves the WebChannel on this port by default; the market injects
# WORKSWARM_GATEWAY_API_URL for the app, but a hook runs outside the market.
DEFAULT_GATEWAY = "ws://127.0.0.1:29000/ws"

EXIT_OK = 0
EXIT_BLOCKED = 1
EXIT_UNVERIFIED = 2


def git(*args: str, cwd: Path | str | None = None) -> str:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def resolve_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    toplevel = git("rev-parse", "--show-toplevel")
    return Path(toplevel).resolve() if toplevel else Path.cwd().resolve()


def hooks_dir(root: Path) -> Path:
    relative = git("rev-parse", "--git-path", "hooks", cwd=root)
    target = Path(relative) if relative else Path(".git") / "hooks"
    return target if target.is_absolute() else (root / target)


def _sh_quote(value: str) -> str:
    return "'" + str(value).replace("'", "'\"'\"'") + "'"


def hook_script(root: Path, python: str, gate: str, timeout: int, extra: str = "") -> str:
    args = " ".join(part for part in ["--quiet", f"--timeout {timeout}", extra] if part)
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER} — installed by apps/code-consultant/scripts/gate.py\n"
        "# Remove this file or run `gate.py --uninstall` to disable the gate.\n"
        f"exec {_sh_quote(python)} {_sh_quote(gate)} "
        f"--project {_sh_quote(root.as_posix())} {args} \"$@\"\n"
    )


def install_hook(root: Path, args) -> int:
    directory = hooks_dir(root)
    target = directory / "pre-commit"
    script = hook_script(root, sys.executable, str(Path(__file__).resolve()),
                         args.timeout, "--strict" if args.strict else "")
    if target.exists() and not args.force:
        existing = target.read_text(encoding="utf-8", errors="replace")
        if HOOK_MARKER not in existing:
            print(f"refusing to overwrite {target}: it is not a code-consultant hook "
                  f"(use --force)", file=sys.stderr)
            return EXIT_UNVERIFIED
    try:
        directory.mkdir(parents=True, exist_ok=True)
        # LF endings on purpose: git runs hooks through its own sh.
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(script)
        os.chmod(target, 0o755)
    except OSError as exc:
        print(f"could not install the hook: {exc}", file=sys.stderr)
        return EXIT_UNVERIFIED
    print(f"installed {target}")
    print(f"python: {sys.executable}")
    print(f"gate:   {Path(__file__).resolve()}")
    print(f"root:   {root}")
    return EXIT_OK


def uninstall_hook(root: Path) -> int:
    target = hooks_dir(root) / "pre-commit"
    if not target.is_file():
        print(f"nothing to remove: {target} does not exist", file=sys.stderr)
        return EXIT_OK
    existing = target.read_text(encoding="utf-8", errors="replace")
    if HOOK_MARKER not in existing:
        print(f"not removing {target}: it was not installed by this app", file=sys.stderr)
        return EXIT_UNVERIFIED
    target.unlink()
    print(f"removed {target}")
    return EXIT_OK


def load_core(root: Path, gateway: str, project_id: str):
    """Import the app's server module with the hook's environment applied."""
    os.environ["WORKSWARM_APP_PROJECT_DIR"] = str(root)
    os.environ["WORKSWARM_GATEWAY_API_URL"] = gateway
    if project_id:
        os.environ["WORKSWARM_APP_PROJECT_ID"] = project_id
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import app_server  # noqa: PLC0415 - imported late so the env above is in effect

    app_server.PROJECT_DIR = str(root)
    app_server.GATEWAY_URL = gateway
    if project_id:
        app_server.PROJECT_ID = project_id
    return app_server


def _say(text: str, args, important: bool = False) -> None:
    if args.quiet and not important:
        return
    print(text, file=sys.stdout if important else sys.stderr, flush=True)


def _lint_line(lint: dict) -> str:
    parts = []
    for key in ("ruff", "types"):
        info = (lint or {}).get(key) or {}
        if not info:
            continue
        label = info.get("tool") or key
        if not info.get("available"):
            parts.append(f"{label} n/a")
        else:
            parts.append(f"{label} {info.get('total', 0)}")
    return ", ".join(parts)


def report(decision: dict, args, result: dict | None = None) -> int:
    result = result or {}
    payload = {
        "blocked": bool(decision.get("blocked")),
        "verdict": decision.get("verdict", ""),
        "reasons": decision.get("reasons", []),
        "blockers": decision.get("blockers", []),
        "syntax_errors": decision.get("syntax_errors", []),
        "rule": decision.get("rule", ""),
        "findings": [
            {
                "severity": f.get("severity", ""),
                "title": f.get("title", ""),
                "file": f.get("file", ""),
                "line": f.get("line"),
                "check": f.get("check", {}),
            }
            for f in (result.get("findings") or [])
        ],
        "lint": result.get("lint") or {},
        "overridden": bool(args.allow_block),
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        lint = _lint_line((result.get("lint") or {}))
        label = decision.get("verdict") or ("syntax only" if decision.get("syntax_errors") else "n/a")
        head = f"code-consultant gate · verdict {label}"
        if lint:
            head += f" · {lint}"
        # The decision goes to stdout as one block: mixing it with the progress
        # lines on stderr would interleave the two streams in a hook's output.
        _say(head, args, important=True)
        if decision.get("blocked"):
            _say(f"  BLOCKED — {'; '.join(decision.get('reasons') or [])}", args, important=True)
            for item in decision.get("blockers") or []:
                _say(f"    high  {item['title']} — {item['file']}:{item['line']}",
                     args, important=True)
            for line in decision.get("syntax_errors") or []:
                _say(f"    syntax  {line}", args, important=True)
            if args.allow_block:
                _say("  overridden by --allow-block", args, important=True)
            else:
                _say("  fix the finding, or commit again with "
                     "`gate.py --allow-block` / git commit --no-verify", args, important=True)
        else:
            _say("  allowed", args, important=True)
    if decision.get("blocked") and not args.allow_block:
        return EXIT_BLOCKED
    return EXIT_OK


def cannot_verify(message: str, args) -> int:
    if args.strict:
        print(f"gate could not verify this change: {message}", file=sys.stderr, flush=True)
        return EXIT_UNVERIFIED
    print(f"gate skipped (fail-open): {message}", file=sys.stderr, flush=True)
    print("  use --strict to make this fail the commit", file=sys.stderr, flush=True)
    return EXIT_OK


def gate(root: Path, args) -> int:
    if not (root / ".git").exists() and not git("rev-parse", "--git-dir", cwd=root):
        return cannot_verify(f"{root} is not a git repository", args)

    gateway = (args.gateway or os.environ.get("CODE_CONSULTANT_GATEWAY")
               or os.environ.get("WORKSWARM_GATEWAY_API_URL") or DEFAULT_GATEWAY)
    try:
        core = load_core(root, gateway, args.project_id or "")
    except Exception as exc:  # noqa: BLE001 - reported, never raised at the user
        return cannot_verify(f"the app is not importable: {exc}", args)

    try:
        return _gate(core, root, gateway, args)
    finally:
        # The session is created with persist_session=False, but leaving the
        # socket open still costs the gateway a live session until it times out.
        try:
            if core.BRIDGE is not None:
                core.BRIDGE.close()
        except Exception:  # noqa: BLE001 - shutdown must never change the verdict
            pass


def _gate(core, root: Path, gateway: str, args) -> int:
    _say(f"gate · {root} · gateway {gateway}", args)
    try:
        cheap = core.collect_facts(with_diff=True, with_lint=False, staged=True)
    except Exception as exc:  # noqa: BLE001 - facts are best effort here
        return cannot_verify(f"collecting facts failed: {type(exc).__name__}: {exc}", args)

    syntax = [c for c in (cheap.get("checks") or []) if "SYNTAX ERROR" in str(c).upper()]
    if syntax:
        # No point spending a model call on code that does not compile.
        return report(core.gate_decision("", [], cheap.get("checks")), args)

    if not cheap.get("changed") and not (cheap.get("diff") or "").strip():
        _say("gate · nothing staged, nothing to review", args, important=True)
        return EXIT_OK

    def emit(kind: str, payload: dict) -> None:
        if kind == "status" and payload.get("text"):
            _say(f"  … {payload['text']}", args)

    try:
        result = core.run_review(
            "diff", "", "", False, emit,
            with_lint=not args.no_lint, staged=True, timeout=args.timeout,
        )
    except Exception as exc:  # noqa: BLE001 - the hook must survive a dead gateway
        return cannot_verify(f"the review failed: {type(exc).__name__}: {exc}", args)

    decision = result.get("gate") or core.gate_decision(result.get("verdict"),
                                                       result.get("findings"), [])
    return report(decision, args, result)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="gate.py",
        description="Refuse a commit the Code Consultant app could not substantiate.",
    )
    parser.add_argument("--project", help="repository root (default: git toplevel of cwd)")
    parser.add_argument("--gateway", help="WorkSwarm gateway WebSocket URL")
    parser.add_argument("--project-id", default="", help="WorkSwarm project id for the session")
    parser.add_argument("--timeout", type=int, default=900, help="review timeout in seconds")
    parser.add_argument("--allow-block", action="store_true",
                        help="report the verdict but exit 0 anyway")
    parser.add_argument("--strict", action="store_true",
                        help="exit 2 when the gate cannot verify (default: fail-open)")
    parser.add_argument("--no-lint", action="store_true",
                        help="skip ruff and the type checker")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--quiet", action="store_true",
                        help="only print the decision, not the progress")
    parser.add_argument("--install", action="store_true", help="install the pre-commit hook")
    parser.add_argument("--uninstall", action="store_true", help="remove the pre-commit hook")
    parser.add_argument("--force", action="store_true", help="overwrite a foreign hook")
    parser.add_argument("--print-hook", action="store_true",
                        help="print the hook script and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = resolve_root(args.project)

    if args.print_hook:
        print(hook_script(root, sys.executable, str(Path(__file__).resolve()),
                          args.timeout, "--strict" if args.strict else ""), end="")
        return EXIT_OK
    if args.install:
        return install_hook(root, args)
    if args.uninstall:
        return uninstall_hook(root)
    return gate(root, args)


if __name__ == "__main__":
    sys.exit(main())
