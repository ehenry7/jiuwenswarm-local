"""Code Consultant — an App Market app that reviews code without inventing facts.

The split of responsibility is the whole point:

* the **app** gathers ground truth (git state, diff, syntax, markers, ruff,
  type-checker) with plain read-only subprocess calls;
* the **model** only judges that material, in a strict output shape;
* the **app** then verifies every finding against the filesystem and marks what
  it could not confirm — so the UI can tell "the model said it" apart from
  "the file says it".

Two things sit on top of that split:

* a **gate** that turns the same material into an exit code, so a pre-commit
  hook can refuse a change the app itself could not substantiate;
* an optional second session that critiques the first answer before the user
  reads it.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

APP_ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = os.environ.get("WORKSWARM_APP_LOG", "")


def log(message: str) -> None:
    """The market owns stdio, so diagnostics go to its own log file."""
    if not LOG_PATH:
        return
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%H:%M:%S')} {message}\n")
    except OSError:
        pass


def _log_uncaught(exc_type, exc, tb) -> None:
    import traceback

    log("UNCAUGHT " + "".join(traceback.format_exception(exc_type, exc, tb)))


GATEWAY_URL = os.environ.get("WORKSWARM_GATEWAY_API_URL", "")
PROJECT_ID = os.environ.get("WORKSWARM_APP_PROJECT_ID", "")
PROJECT_DIR = os.environ.get("WORKSWARM_APP_PROJECT_DIR", "")
WORK_MODE = os.environ.get("WORKSWARM_APP_WORK_MODE", "") or "code"
STATUS_TOKEN = os.environ.get("WORKSWARM_STATUS_TOKEN", "")

MAX_DIFF_CHARS = 16000
MAX_SNIPPET_CHARS = 20000
MAX_FILE_BYTES = 200_000
MAX_UNTRACKED_FILES = 4
MAX_QUERY_CHARS = 24000

# Static analysis knobs. Both tools are optional: the facts layer reports what
# it could not run instead of failing the review.
LINT_ENABLED = os.environ.get("CODE_CONSULTANT_LINT", "on").strip().lower() not in {"off", "0", "no"}
MAX_LINT_FILES = 20
MAX_LINT_ITEMS = 12
RUFF_TIMEOUT = float(os.environ.get("CODE_CONSULTANT_RUFF_TIMEOUT") or 60)
TYPES_TIMEOUT = float(os.environ.get("CODE_CONSULTANT_TYPES_TIMEOUT") or 150)

GATE_RULE = (
    "block when the verdict is block and at least one high finding was located "
    "on disk, or when a changed python file does not compile"
)

CONSULTANT_RULES = """\
You are a senior engineer reviewing code inside a local IDE panel. The panel
has already collected the facts below; treat them as authoritative and do not
speculate beyond them.

Rules:
- Ground every claim in the supplied facts or the supplied code. Never invent a
  path, symbol, line number or test result.
- Linter and type-checker output is ground truth: you may cite it, but quote the
  rule code and the line as given instead of paraphrasing a diagnostic away.
- If something cannot be checked from the material, describe it as a question
  and say what would settle it.
- Prefer few, sharp findings over a long list. At most 6.
- Be concrete about the fix; one or two sentences.

Reply in exactly this shape:

VERDICT: pass | caution | block
<2-4 sentences of reasoning, no headings, no lists>

```json
{
  "verdict": "pass|caution|block",
  "findings": [
    {
      "severity": "high|medium|low|question",
      "title": "short label",
      "file": "path relative to the project root, or empty",
      "line": 123,
      "evidence": "what in the material supports this",
      "fix": "the concrete change"
    }
  ],
  "next_actions": ["one concrete next step", "..."]
}
```
"""

CRITIC_RULES = """\
You are a skeptical reviewer of another engineer's code review. You get the
same facts they got plus their draft. Point out only material problems:
claims the facts do not support, wrong conclusions, missed high-severity issues.

Answer with at most 5 short bullets, each starting with "- ". No praise, no
restating the draft. If the draft is sound, reply exactly: NO_MATERIAL_CORRECTIONS
"""


# ── facts ────────────────────────────────────────────────────────────────


def run_cmd(args: list[str], timeout: float = 20, cwd: Path | None = None) -> tuple[int, str, str]:
    try:
        done = subprocess.run(
            args,
            cwd=str(cwd or PROJECT_DIR) or None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return done.returncode, done.stdout, done.stderr
    except FileNotFoundError:
        return 127, "", f"{args[0]} is not available"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def project_root() -> Path | None:
    if not PROJECT_DIR:
        return None
    root = Path(PROJECT_DIR).expanduser()
    return root if root.is_dir() else None


def _trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… truncated ({len(text) - limit} more characters)"


def _python_syntax_check(root: Path, paths: list[str]) -> list[str]:
    results = []
    for rel in paths:
        if not rel.endswith(".py"):
            continue
        target = (root / rel).resolve()
        try:
            if not target.is_relative_to(root.resolve()) or not target.is_file():
                continue
            if target.stat().st_size > MAX_FILE_BYTES:
                results.append(f"{rel}: skipped (file too large)")
                continue
            source = target.read_text(encoding="utf-8", errors="replace")
            compile(source, str(target), "exec")
            results.append(f"{rel}: syntax ok")
        except SyntaxError as exc:
            results.append(f"{rel}: SYNTAX ERROR line {exc.lineno}: {exc.msg}")
        except (OSError, ValueError) as exc:
            results.append(f"{rel}: unreadable ({type(exc).__name__})")
    return results


def _marker_scan(root: Path, paths: list[str]) -> list[str]:
    markers = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
    found = []
    for rel in paths[:12]:
        target = (root / rel).resolve()
        try:
            if not target.is_relative_to(root.resolve()) or not target.is_file():
                continue
            if target.stat().st_size > MAX_FILE_BYTES:
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if markers.search(line):
                found.append(f"{rel}:{lineno}: {line.strip()[:120]}")
    return found[:20]


def _tool_path(name: str) -> str:
    """Prefer the tool installed next to the running interpreter (the app venv)."""
    exe = name + (".exe" if os.name == "nt" else "")
    try:
        sibling = Path(sys.executable).with_name(exe)
        if sibling.is_file():
            return str(sibling)
    except (OSError, ValueError):
        pass
    return shutil.which(name) or ""


def _tool_version(tool: str) -> str:
    code, out, err = run_cmd([tool, "--version"], timeout=20)
    first = (out or err).strip().splitlines()
    if code != 0 or not first:
        return ""
    text = first[0].strip()
    # "ruff 0.17.6" / "mypy 2.4.1 (compiled: yes)" → keep just the version part.
    prefix = Path(tool).stem.lower()
    if text.lower().startswith(prefix):
        text = text[len(prefix):].strip()
    return text[:60]


def _rel(root: Path, filename: str) -> str:
    try:
        return Path(filename).resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(filename)


def _lint_targets(paths: list[str]) -> list[str]:
    return [p for p in paths if p.endswith(".py")][:MAX_LINT_FILES]


def _lint_excerpt(items: list[dict], total: int) -> list[str]:
    lines = [f"- {i['code']} {i['message']} ({i['file']}:{i['line']})" for i in items]
    if total > len(items):
        lines.append(f"- … {total - len(items)} more, not listed")
    return lines


def _ruff_facts(root: Path, paths: list[str]) -> dict:
    """`ruff check --output-format=json` on the changed python files."""
    result: dict = {"tool": "ruff", "available": False, "version": "", "total": 0,
                    "by_code": {}, "items": [], "note": ""}
    tool = _tool_path("ruff")
    if not tool:
        result["note"] = "not installed — lint facts unavailable"
        return result
    result["available"] = True
    result["version"] = _tool_version(tool)
    targets = _lint_targets(paths)
    if not targets:
        result["note"] = "no changed python files to lint"
        return result
    started = time.monotonic()
    code, out, err = run_cmd(
        [tool, "check", "--no-cache", "--output-format=json", *targets],
        timeout=RUFF_TIMEOUT,
        cwd=root,
    )
    result["elapsed"] = round(time.monotonic() - started, 1)
    if code == 124:
        result["note"] = f"timed out after {RUFF_TIMEOUT:.0f}s"
        return result
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        detail = (err or out or "").strip().splitlines()
        result["note"] = f"unusable output (exit {code}): {detail[-1][:160] if detail else 'no detail'}"
        return result
    if not isinstance(rows, list):
        result["note"] = "unexpected ruff output shape"
        return result

    by_code: dict[str, int] = {}
    items: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        rule = str(row.get("code") or row.get("name") or "?")
        by_code[rule] = by_code.get(rule, 0) + 1
        if len(items) < MAX_LINT_ITEMS:
            location = row.get("location") or {}
            items.append({
                "code": rule,
                "message": str(row.get("message") or "")[:200],
                "file": _rel(root, str(row.get("filename") or "")),
                "line": location.get("row"),
            })
    result["total"] = len(rows)
    result["by_code"] = dict(sorted(by_code.items(), key=lambda kv: (-kv[1], kv[0])))
    result["items"] = items
    if not rows:
        result["note"] = "no violations"
    return result


def _parse_pyright(root: Path, raw: str) -> tuple[int, dict[str, int], list[dict], str]:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return 0, {}, [], "unreadable pyright output"
    rows = data.get("generalDiagnostics") or []
    by_code: dict[str, int] = {}
    items: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        rule = str(row.get("rule") or row.get("severity") or "?")
        by_code[rule] = by_code.get(rule, 0) + 1
        if len(items) < MAX_LINT_ITEMS:
            start = (row.get("range") or {}).get("start") or {}
            line = start.get("line")
            items.append({
                "code": rule,
                "message": str(row.get("message") or "").replace("\n", " ")[:200],
                "file": _rel(root, str(row.get("file") or "")),
                "line": int(line) + 1 if isinstance(line, int) else None,
            })
    return len(rows), by_code, items, ""


def _parse_mypy(root: Path, raw: str) -> tuple[int, dict[str, int], list[dict], str]:
    by_code: dict[str, int] = {}
    items: list[dict] = []
    total = 0
    bad = 0
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if not isinstance(row, dict):
            bad += 1
            continue
        total += 1
        rule = str(row.get("code") or row.get("severity") or "?")
        by_code[rule] = by_code.get(rule, 0) + 1
        if len(items) < MAX_LINT_ITEMS:
            items.append({
                "code": rule,
                "message": str(row.get("message") or "").replace("\n", " ")[:200],
                "file": _rel(root, str(row.get("file") or "")),
                "line": row.get("line"),
            })
    note = f"{bad} unparsed output line(s)" if bad else ""
    return total, by_code, items, note


def _typecheck_facts(root: Path, paths: list[str]) -> dict:
    """Whichever type checker is installed: pyright if present, else mypy."""
    result: dict = {"tool": "", "available": False, "version": "", "total": 0,
                    "by_code": {}, "items": [], "note": ""}
    targets = _lint_targets(paths)
    pyright = _tool_path("pyright")
    mypy = _tool_path("mypy")
    if pyright:
        result["tool"] = "pyright"
        tool, args, parse = pyright, ["--outputjson", *targets], _parse_pyright
    elif mypy:
        result["tool"] = "mypy"
        # The cache must never land inside the reviewed repository: the facts
        # layer is read-only, and a stray .mypy_cache would show up as a change.
        cache = Path(tempfile.gettempdir()) / "code-consultant-mypy-cache"
        tool, args = mypy, [
            "--output=json", "--no-error-summary", "--no-color-output",
            "--ignore-missing-imports", "--cache-dir", str(cache), *targets,
        ]
        parse = _parse_mypy
    else:
        result["tool"] = "type checker"
        result["note"] = "neither pyright nor mypy is installed — type facts unavailable"
        return result

    result["available"] = True
    result["version"] = _tool_version(tool)
    if not targets:
        result["note"] = "no changed python files to check"
        return result

    started = time.monotonic()
    code, out, err = run_cmd([tool, *args], timeout=TYPES_TIMEOUT, cwd=root)
    result["elapsed"] = round(time.monotonic() - started, 1)
    if code == 124:
        result["note"] = f"timed out after {TYPES_TIMEOUT:.0f}s"
        return result
    total, by_code, items, note = parse(root, out)
    if code not in (0, 1) and not total and note:
        tail = (err or "").strip().splitlines()
        result["note"] = f"{note}: {tail[-1][:160] if tail else 'no detail'}"
        return result
    result["total"] = total
    result["by_code"] = dict(sorted(by_code.items(), key=lambda kv: (-kv[1], kv[0])))
    result["items"] = items
    result["note"] = note or ("no diagnostics" if not total else "")
    return result


def collect_lint(root: Path, paths: list[str]) -> dict:
    """Run both tools concurrently so the review pays max(), not sum()."""
    if not LINT_ENABLED:
        return {"enabled": False,
                "ruff": {"tool": "ruff", "available": False, "note": "disabled by CODE_CONSULTANT_LINT"},
                "types": {"tool": "type checker", "available": False,
                          "note": "disabled by CODE_CONSULTANT_LINT"}}
    results: dict = {}
    jobs = {"ruff": _ruff_facts, "types": _typecheck_facts}

    def work(name: str, fn) -> None:
        try:
            results[name] = fn(root, paths)
        except Exception as exc:  # noqa: BLE001 - a broken tool must not break the review
            results[name] = {"tool": name, "available": False, "total": 0, "by_code": {},
                             "items": [], "note": f"{type(exc).__name__}: {exc}"}

    threads = [threading.Thread(target=work, args=(name, fn), daemon=True)
               for name, fn in jobs.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    results["enabled"] = True
    return results


def lint_lines(lint: dict) -> list[str]:
    """Compact, model-facing rendering of the static-analysis facts."""
    lines: list[str] = []
    for key in ("ruff", "types"):
        info = lint.get(key) or {}
        if not info:
            continue
        label = info.get("tool") or key
        version = info.get("version") or ""
        head = f"- {label} {version}".rstrip()
        if not info.get("available"):
            lines.append(f"{head}: unavailable — {info.get('note') or 'not installed'}")
            continue
        lines.append(f"{head}: {info.get('total', 0)} finding(s)")
        if info.get("note"):
            lines.append(f"  {info['note']}")
        if info.get("by_code"):
            top = ", ".join(f"{code}×{count}" for code, count in list(info["by_code"].items())[:8])
            lines.append(f"  by rule: {top}")
        lines.extend("  " + line for line in _lint_excerpt(info.get("items") or [], info.get("total", 0)))
    return lines


def lint_summary(lint: dict) -> dict:
    """The small, JSON-safe slice the sidebar needs."""
    out: dict = {"enabled": bool(lint.get("enabled")), "lines": lint_lines(lint), "tools": {}}
    for key in ("ruff", "types"):
        info = lint.get(key) or {}
        out["tools"][key] = {
            "tool": info.get("tool", ""),
            "version": info.get("version", ""),
            "available": bool(info.get("available")),
            "total": info.get("total", 0),
            "note": info.get("note", ""),
            "elapsed": info.get("elapsed"),
        }
    return out


def _untracked_sources(root: Path, paths: list[str]) -> list[dict]:
    """New files are the normal case in vibe coding, so show the model their heads."""
    blobs = []
    candidates = [p for p in paths if re.search(r"\.(py|js|ts|tsx|jsx|go|rs|java|c|cc|cpp|h|html|css)$", p)]
    candidates.sort(key=lambda rel: (root / rel).stat().st_mtime if (root / rel).is_file() else 0, reverse=True)
    for rel in candidates[:MAX_UNTRACKED_FILES]:
        target = (root / rel).resolve()
        try:
            if not target.is_relative_to(root.resolve()) or not target.is_file():
                continue
            if target.stat().st_size > MAX_FILE_BYTES:
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        blobs.append({"path": rel, "excerpt": _trim(text, 4000)})
    return blobs


def collect_facts(with_diff: bool = True, with_lint: bool = True, staged: bool = False) -> dict:
    root = project_root()
    facts: dict = {
        "project_dir": str(root) if root else "",
        "work_mode": WORK_MODE,
        "diff_scope": "staged" if staged else "worktree",
        "is_git": False,
        "branch": "",
        "changed": [],
        "diffstat": "",
        "diff": "",
        "untracked": [],
        "checks": [],
        "markers": [],
        "lint": {},
        "recent_commits": [],
    }
    if root is None:
        facts["checks"].append("no project directory bound to this app")
        return facts
    if not PROJECT_DIR:
        facts["checks"].append("WORKSWARM_APP_PROJECT_DIR is empty")

    code, out, _ = run_cmd(["git", "rev-parse", "--is-inside-work-tree"])
    if code != 0 or "true" not in out.lower():
        facts["checks"].append("not a git repository — facts limited to the working directory")
        return facts

    facts["is_git"] = True
    _, branch, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    facts["branch"] = branch.strip()

    _, status, _ = run_cmd(["git", "status", "--porcelain"])
    changed = []
    untracked = []
    for line in status.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip().strip('"')
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1]
        if line.startswith("??"):
            untracked.append(rel)
        else:
            changed.append(rel)
    facts["changed"] = changed + untracked

    if with_diff:
        # A pre-commit hook has everything staged, so plain `git diff` would show
        # nothing at all — the gate has to ask for the index instead.
        cached = ["--cached"] if staged else []
        _, stat, _ = run_cmd(["git", "diff", *cached, "--stat"])
        facts["diffstat"] = stat.strip()
        _, diff, _ = run_cmd(["git", "diff", *cached])
        facts["diff"] = _trim(diff, MAX_DIFF_CHARS)
    facts["untracked"] = _untracked_sources(root, untracked)

    _, log_out, _ = run_cmd(["git", "log", "-3", "--oneline"])
    facts["recent_commits"] = [line for line in log_out.splitlines() if line.strip()]

    facts["checks"] = _python_syntax_check(root, changed) or ["no changed python files to compile"]
    facts["markers"] = _marker_scan(root, changed + untracked)
    if with_lint:
        lint_started = time.monotonic()
        facts["lint"] = collect_lint(root, changed + untracked)
        log(f"lint finished in {time.monotonic() - lint_started:.1f}s")
    return facts


def facts_for_prompt(facts: dict, snippet: str = "", question: str = "") -> str:
    lines = [
        f"Project: {facts['project_dir'] or 'unknown'}",
        f"Git branch: {facts['branch'] or 'n/a'}",
        f"Diff scope: {'index (staged)' if facts.get('diff_scope') == 'staged' else 'working tree'}",
        f"Working mode: {WORK_MODE}",
        "",
        "Changed paths:",
        *(f"- {p}" for p in facts["changed"][:40]),
    ]
    if facts["diffstat"]:
        lines += ["", "Diff stat:", facts["diffstat"]]

    if facts["diff"].strip():
        lines += ["", "Tracked diff:", "```diff", facts["diff"], "```"]

    if facts["untracked"]:
        lines.append("")
        lines.append("New (untracked) files, head of each:")
        for item in facts["untracked"]:
            lines += [f"--- {item['path']}", "```", item["excerpt"], "```"]

    if facts["checks"]:
        lines += ["", "Local checks (authoritative):", *(f"- {c}" for c in facts["checks"])]
    if facts.get("lint"):
        static = lint_lines(facts["lint"])
        if static:
            lines += ["", "Static analysis (authoritative, run by the app):", *static]
    if facts["markers"]:
        lines += ["", "Marker lines found:", *(f"- {m}" for m in facts["markers"])]
    if facts["recent_commits"]:
        lines += ["", "Recent commits:", *(f"- {c}" for c in facts["recent_commits"])]

    if snippet:
        # Keep the subject of the review near the top: the assembled prompt is
        # trimmed from the end, so a trailing snippet is the first thing lost.
        block = ["", "Code supplied by the user:", "```", _trim(snippet, MAX_SNIPPET_CHARS), "```"]
        lines = lines[:3] + block + lines[3:]

    lines += ["", f"Request: {question or 'Review for correctness, edge cases and risk.'}"]
    return _trim("\n".join(lines), MAX_QUERY_CHARS)


JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


def split_answer(text: str) -> tuple[str, dict | None]:
    """Separate the prose the user reads from the structured findings."""
    payload = None
    matches = JSON_BLOCK.findall(text)
    for raw in reversed(matches):
        try:
            candidate = json.loads(raw)
        except ValueError:
            continue
        if isinstance(candidate, dict):
            payload = candidate
            break
    prose = JSON_BLOCK.sub("", text).strip()
    prose = re.sub(r"^VERDICT:\s*[a-z]+\s*", "", prose, flags=re.IGNORECASE).strip()
    if payload is not None and not prose:
        prose = str(payload.get("summary") or "").strip()
    return prose, payload


def verify_findings(findings: list, root: Path | None) -> list:
    """Attach what the filesystem actually says about each claim."""
    out = []
    for item in findings:
        if not isinstance(item, dict):
            continue
        check: dict = {}
        rel = str(item.get("file") or "").strip()
        if rel and root is not None:
            try:
                target = (root / rel).resolve()
                inside = target.is_relative_to(root.resolve())
            except (OSError, ValueError):
                inside = False
                target = None
            if not inside or target is None:
                check = {"file_exists": False, "note": "path escapes the project root"}
            elif not target.is_file():
                check = {"file_exists": False, "note": "file not found in the working tree"}
            else:
                check["file_exists"] = True
                try:
                    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    lines = []
                line = item.get("line")
                if isinstance(line, int) and 1 <= line <= max(len(lines), 1):
                    check["line_in_range"] = True
                    check["source_line"] = f"{line:>5} | {lines[line - 1][:160]}"
                elif line not in (None, ""):
                    check["line_in_range"] = False
                    check["note"] = f"file has {len(lines)} lines"
        elif rel:
            check = {"note": "no project directory bound"}
        item = dict(item)
        item["check"] = check
        out.append(item)
    return out


def gate_decision(verdict: str, findings: list, checks: list | None = None) -> dict:
    """Decide whether this review should stop a commit.

    A finding can only block when the model rated it high *and* the app found
    the file at the claimed line. Anything the app could not locate is the
    model's opinion, and an opinion is not allowed to fail a commit.
    """
    blockers = []
    for item in findings or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("severity") or "").strip().lower() != "high":
            continue
        check = item.get("check") or {}
        if check.get("file_exists") is not True:
            continue
        if check.get("line_in_range") is False:
            continue
        blockers.append({
            "severity": "high",
            "title": str(item.get("title") or "untitled finding"),
            "file": str(item.get("file") or ""),
            "line": item.get("line"),
        })
    syntax_errors = [c for c in (checks or []) if "SYNTAX ERROR" in str(c).upper()]

    reasons = []
    normalized = str(verdict or "").strip().lower()
    if normalized == "block" and blockers:
        reasons.append(f"verdict block with {len(blockers)} verified high finding(s)")
    if syntax_errors:
        reasons.append(f"{len(syntax_errors)} changed python file(s) do not compile")
    return {
        "blocked": bool(reasons),
        "verdict": normalized,
        "rule": GATE_RULE,
        "reasons": reasons,
        "blockers": blockers,
        "syntax_errors": syntax_errors,
    }


# ── gateway ──────────────────────────────────────────────────────────────


class RoleSession:
    """One app_role session with its own socket, streaming deltas to a queue."""

    def __init__(self, role_instructions: str, title: str) -> None:
        self._rules = role_instructions
        self._title = title
        self._ws = None
        self._session_id = ""
        self._mode = ""
        self._create_token = f"{title}-{uuid.uuid4().hex}"

    async def _connect(self):
        import websockets

        ws = await websockets.connect(
            GATEWAY_URL, max_size=8 * 2**20, open_timeout=15, ping_interval=20, ping_timeout=60
        )
        ack = json.loads(await asyncio.wait_for(ws.recv(), 15))
        if ack.get("event") != "connection.ack":
            await ws.close()
            raise RuntimeError("Gateway did not send connection.ack")
        return ws

    async def _request(self, method: str, params: dict, *, stream: bool = False, timeout: float = 300):
        if self._ws is None:
            self._ws = await self._connect()
        request_id = method + "-" + uuid.uuid4().hex[:10]
        frame = {"type": "req", "id": request_id, "method": method, "params": params}
        if stream:
            frame["is_stream"] = True
        await self._ws.send(json.dumps(frame, ensure_ascii=False))
        while True:
            try:
                raw = await asyncio.wait_for(self._ws.recv(), timeout)
            except asyncio.TimeoutError:
                raise RuntimeError(f"{method} got no reply within {timeout:.0f}s") from None
            data = json.loads(raw)
            kind = data.get("type")
            if kind == "res" and data.get("id") == request_id:
                if not data.get("ok"):
                    raise RuntimeError(str(data.get("error") or "request failed"))
                if not stream:
                    return data.get("payload") or {}
            elif kind == "event":
                event = data.get("event")
                payload = data.get("payload") or {}
                if event == "chat.final" and stream:
                    return payload
                if event == "chat.error" and stream:
                    raise RuntimeError(str(payload.get("error") or "chat failed"))

    async def ensure(self):
        if self._session_id:
            return
        started = time.monotonic()
        payload = await self._request("session.create", {
            "create_token": self._create_token,
            "execution_profile": "app_role",
            "mode": "agent",
            "work_mode": WORK_MODE,
            "project_id": PROJECT_ID,
            "persist_session": False,
            "title": self._title,
            "role_instructions": self._rules,
        }, timeout=180)
        self._session_id = str(payload.get("session_id") or "")
        self._mode = str(payload.get("mode") or "agent")
        log(f"{self._title}: session {self._session_id} mode={self._mode} "
            f"ready in {time.monotonic() - started:.1f}s")
        if not self._session_id:
            raise RuntimeError("session.create returned no session_id")

    async def turn(self, query: str, emit) -> str:
        await self.ensure()
        request_id = "turn-" + uuid.uuid4().hex[:8]
        frame = {
            "type": "req", "id": request_id, "method": "chat.send", "is_stream": True,
            "params": {"session_id": self._session_id, "mode": self._mode,
                       "work_mode": WORK_MODE, "query": query},
        }
        if self._ws is None:
            self._ws = await self._connect()
        await self._ws.send(json.dumps(frame, ensure_ascii=False))

        text = ""
        while True:
            try:
                raw = await asyncio.wait_for(self._ws.recv(), 600)
            except asyncio.TimeoutError:
                raise RuntimeError(f"{self._title} produced nothing for 600s") from None
            data = json.loads(raw)
            kind = data.get("type")
            if kind == "res" and data.get("id") == request_id:
                if not data.get("ok"):
                    raise RuntimeError(str(data.get("error") or "chat.send rejected"))
            elif kind == "event":
                event = data.get("event")
                payload = data.get("payload") or {}
                if payload.get("session_id") not in (None, self._session_id):
                    continue
                if event == "chat.delta":
                    chunk = payload.get("content") or ""
                    if chunk:
                        text += chunk
                        emit("delta", {"text": chunk})
                elif event == "chat.final":
                    final = payload.get("content") or text
                    if final[: len(text)] != text:
                        tail = final[len(text):] if final.startswith(text) else final
                        if tail:
                            emit("delta", {"text": tail})
                    return final
                elif event == "chat.error":
                    raise RuntimeError(str(payload.get("error") or "chat failed"))

    async def close(self):
        if self._ws is None:
            return
        try:
            if self._session_id:
                await self._request("session.delete", {"session_ids": [self._session_id]}, timeout=10)
        except Exception:
            pass
        try:
            await self._ws.close()
        except Exception:
            pass
        self._ws = None


class Bridge:
    """Background loop; HTTP threads submit coroutines and read a queue."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._run, name="consultant-loop", daemon=True).start()
        self.consultant = RoleSession(CONSULTANT_RULES, "Code Consultant")
        self.critic = RoleSession(CRITIC_RULES, "Code Consultant Critic")

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def close(self) -> None:
        for session in (self.consultant, self.critic):
            try:
                self.submit(session.close()).result(10)
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)


BRIDGE: Bridge | None = None
SERVER: ThreadingHTTPServer | None = None
CONTEXT: dict = {}
LAST_LINT: dict = {}


def set_project_dir(path: str) -> None:
    """Let a headless caller (the gate) point the facts layer at a repository."""
    global PROJECT_DIR
    PROJECT_DIR = str(path)


def ensure_bridge() -> Bridge:
    global BRIDGE
    if BRIDGE is None:
        if not GATEWAY_URL:
            raise RuntimeError("WorkSwarm Gateway address is not configured")
        BRIDGE = Bridge()
    return BRIDGE


async def _review_core(mode: str, snippet: str, question: str, second: bool, emit,
                       with_lint: bool = True, staged: bool = False) -> dict:
    """The whole review, free of HTTP: facts → model → verification → gate."""
    global LAST_LINT
    emit("status", {"text": "Collecting repository facts…"})
    started = time.monotonic()
    facts = await asyncio.to_thread(collect_facts, mode == "diff", with_lint, staged)
    LAST_LINT = facts.get("lint") or {}
    if mode == "snippet":
        # A parse check on pasted code is a fact the model cannot produce itself.
        try:
            compile(snippet, "<snippet>", "exec")
            snippet_check = "pasted snippet parses as Python 3"
        except SyntaxError as exc:
            snippet_check = f"pasted snippet has a SyntaxError at line {exc.lineno}: {exc.msg}"
        facts["checks"] = [snippet_check] + list(facts.get("checks") or [])
    query = facts_for_prompt(facts, snippet if mode == "snippet" else "", question)
    log(f"review mode={mode} facts in {time.monotonic() - started:.1f}s, prompt {len(query)} chars")

    emit("status", {"text": "Reviewing with Jiuwen…"})
    answer = await ensure_bridge().consultant.turn(query, emit)
    log(f"consultant answered in {time.monotonic() - started:.1f}s, {len(answer)} chars")
    prose, payload = split_answer(answer)

    findings: list = []
    verdict = ""
    actions: list = []
    if payload:
        verdict = str(payload.get("verdict") or "").strip().lower()
        findings = payload.get("findings") or []
        actions = [str(a) for a in (payload.get("next_actions") or []) if str(a).strip()]
        if not verdict:
            match = re.search(r"VERDICT:\s*(pass|caution|block)", answer, re.IGNORECASE)
            verdict = match.group(1).lower() if match else ""

    emit("status", {"text": "Checking findings against the files…"})
    verified = await asyncio.to_thread(verify_findings, findings, project_root())
    gate = gate_decision(verdict, verified, facts.get("checks") or [])

    result = {
        "prose": prose,
        "verdict": verdict,
        "findings": verified,
        "next_actions": actions,
        "gate": gate,
        "lint": lint_summary(facts.get("lint") or {}),
        "summary": f"{len(verified)} finding(s) · "
                   f"{sum(1 for f in verified if f.get('check', {}).get('file_exists'))} located on disk"
                   + (" · gate would block" if gate["blocked"] else ""),
    }
    emit("result", result)

    if second:
        emit("status", {"text": "Second opinion…"})
        # The critic must see the same subject the draft reviewed; trimming the
        # assembled prompt would drop a trailing snippet first.
        if mode == "snippet":
            subject = "CODE UNDER REVIEW\n```\n" + _trim(snippet, 4000) + "\n```"
        else:
            subject = ("CHANGE UNDER REVIEW\n```diff\n"
                       + _trim(facts.get("diff") or facts.get("diffstat") or "(no tracked diff)", 6000)
                       + "\n```")
        critique_query = (
            subject
            + "\n\nREPOSITORY FACTS\n" + _trim(facts_for_prompt(facts, "", question), 5000)
            + "\n\nDRAFT REVIEW\n" + _trim(prose, 6000)
        )
        started = time.monotonic()
        try:
            critique = await ensure_bridge().critic.turn(critique_query, lambda *_: None)
            log(f"critic answered in {time.monotonic() - started:.0f}s")
            emit("critique", {"text": critique.strip()})
        except Exception as exc:  # noqa: BLE001 - never lose the primary review
            log(f"critic failed after {time.monotonic() - started:.0f}s: {type(exc).__name__}: {exc}")
            emit("critique", {"text": "", "error": f"{type(exc).__name__}: {exc}"})
    emit("status", {"text": "Done."})
    return result


def run_review(mode: str, snippet: str = "", question: str = "", second: bool = False,
               emit=None, with_lint: bool = True, timeout: float = 1500,
               staged: bool = False) -> dict:
    """Blocking entry point shared by the HTTP stream and the pre-commit gate."""
    bridge = ensure_bridge()
    sink = emit or (lambda *_: None)
    return asyncio.run_coroutine_threadsafe(
        _review_core(mode, snippet, question, second, sink, with_lint, staged), bridge._loop
    ).result(timeout)


def _instance_context() -> dict:
    path = os.environ.get("WORKSWARM_INSTANCE_CONTEXT", "")
    if not path:
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ── http ─────────────────────────────────────────────────────────────────


def _host_allowed(host: str, port: int) -> bool:
    if host in {f"127.0.0.1:{port}", f"localhost:{port}"}:
        return True
    hostname, _, host_port = host.rpartition(":")
    return bool(hostname) and host_port == str(port) and hostname.endswith(".localhost")


class Handler(BaseHTTPRequestHandler):
    server_version = "CodeConsultant/1.0"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _authorized(self) -> bool:
        expected = "Bearer " + STATUS_TOKEN
        return bool(STATUS_TOKEN) and hmac.compare_digest(
            self.headers.get("Authorization", ""), expected
        )

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 2_000_000:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self):
        if not _host_allowed(self.headers.get("Host", ""), self.server.server_port):
            self._json(403, {"error": "forbidden host"})
            return
        path = urlsplit(self.path).path

        if path == "/_workswarm/status":
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {
                "app_id": CONTEXT.get("app_id", ""),
                "instance_id": CONTEXT.get("instance_id", ""),
                "seq": 1,
                "state": "running",
                "detail": "",
            })
            return

        if path == "/api/context":
            # Cheap on purpose: page load must not pay for a type-checker run.
            # The sidebar shows what the last review measured, if anything.
            facts = collect_facts(with_diff=False, with_lint=False)
            self._json(200, {
                "project_dir": facts["project_dir"],
                "work_mode": WORK_MODE,
                "is_git": facts["is_git"],
                "branch": facts["branch"],
                "changed": facts["changed"],
                "diffstat": facts["diffstat"],
                "checks": facts["checks"],
                "lint": lint_summary(LAST_LINT),
                "gate_rule": GATE_RULE,
                "gateway_configured": bool(GATEWAY_URL),
            })
            return

        self._static(path)

    def do_POST(self):
        if not _host_allowed(self.headers.get("Host", ""), self.server.server_port):
            self._json(403, {"error": "forbidden host"})
            return
        path = urlsplit(self.path).path

        if path == "/_workswarm/shutdown":
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {"state": "stopping"})
            threading.Thread(target=self._exit, daemon=True).start()
            return

        if path == "/api/review":
            self._review()
            return

        self._json(404, {"error": "not found"})

    # ── review stream ────────────────────────────────────────────────
    def _review(self) -> None:
        params = self._body()
        mode = str(params.get("mode") or "diff")
        snippet = str(params.get("snippet") or "")
        question = str(params.get("question") or "").strip()
        second = bool(params.get("second_opinion"))
        with_lint = bool(params.get("lint", True))

        if not GATEWAY_URL:
            self._json(503, {"error": "WorkSwarm Gateway address is not configured"})
            return
        if mode == "snippet" and not snippet.strip():
            self._json(400, {"error": "snippet is empty"})
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

        events: queue.Queue = queue.Queue()
        disconnected = threading.Event()

        def emit(kind: str, payload: dict) -> None:
            events.put((kind, payload))

        def pump() -> None:
            while True:
                try:
                    kind, payload = events.get(timeout=15)
                except queue.Empty:
                    if disconnected.is_set():
                        return
                    try:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                    except OSError:
                        disconnected.set()
                        return
                    continue
                if kind == "_end":
                    return
                try:
                    frame = f"event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    self.wfile.write(frame.encode("utf-8"))
                    self.wfile.flush()
                except OSError:
                    disconnected.set()
                    return

        def worker() -> None:
            try:
                run_review(mode, snippet, question, second, emit, with_lint, 1500)
            except Exception as exc:  # noqa: BLE001 - reported to the page
                emit("error", {"message": f"{type(exc).__name__}: {exc}"})
            finally:
                emit("_end", {})

        threading.Thread(target=worker, daemon=True).start()
        # Keep this request open until the stream is finished; returning early
        # would close the socket under the writer thread.
        pump()
        self.close_connection = True

    def _static(self, path: str) -> None:
        relative = path.lstrip("/") or "index.html"
        candidate = (APP_ROOT / relative).resolve()
        try:
            inside = candidate.is_relative_to(APP_ROOT)
        except ValueError:
            inside = False
        if not inside or not candidate.is_file() or any(
            part.startswith(".") for part in candidate.relative_to(APP_ROOT).parts
        ):
            self._json(404, {"error": "not found"})
            return
        types = {
            ".html": "text/html; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".png": "image/png",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
        }
        self._send(200, candidate.read_bytes(),
                   types.get(candidate.suffix.lower(), "application/octet-stream"))

    def _exit(self) -> None:
        time.sleep(0.2)
        if BRIDGE is not None:
            BRIDGE.close()
        if SERVER is not None:
            SERVER.shutdown()


def main() -> None:
    global BRIDGE, SERVER, CONTEXT
    host = os.environ.get("WORKSWARM_APP_HOST", "127.0.0.1")
    port = int(os.environ.get("WORKSWARM_APP_PORT") or os.environ.get("PORT") or "8080")
    sys.excepthook = _log_uncaught
    threading.excepthook = lambda args: log(
        f"THREAD {args.thread.name if args.thread else '?'} failed: {args.exc_value!r}"
    )
    CONTEXT = _instance_context()
    log(f"start host={host} port={port} project={PROJECT_DIR!r} "
        f"gateway={'set' if GATEWAY_URL else 'missing'} instance={CONTEXT.get('instance_id', '')!r}")
    if GATEWAY_URL:
        BRIDGE = Bridge()
    SERVER = ThreadingHTTPServer((host, port), Handler)
    log("listening")
    try:
        print(f"code-consultant on http://{host}:{port} project={PROJECT_DIR!r} "
              f"gateway={'set' if GATEWAY_URL else 'missing'}", flush=True)
    except Exception as exc:  # noqa: BLE001 - the market may hand us a dead stdout
        log(f"stdout unusable: {type(exc).__name__}: {exc}")
    try:
        SERVER.serve_forever()
    except BaseException as exc:  # noqa: BLE001 - last words before the process dies
        log(f"serve_forever crashed: {type(exc).__name__}: {exc}")
        raise
    finally:
        SERVER.server_close()
        log("stopped")


if __name__ == "__main__":
    main()
