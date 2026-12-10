# coding: utf-8
"""Tool-call handlers.

Each handler implements one redirected tool. Handlers are pure with respect to
the agent: they receive the resolved environment plus the tool arguments and
return a :class:`ToolOutcome`. The rail does the substitution, which keeps the
decision logic testable without a callback context.
"""

from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import files
from .errors import RemoteOnlyViolation, RemotePathError, RemoteOpsError
from .guards import local_file_exists, local_project_root
from .hosts import observe_hosts
from .materialize import materialize
from .outcome import ERROR, FORBIDDEN, ToolOutcome
from .paths import classify
from .service import RemoteOpsService
from .target import RemoteTarget
from .transport import DEFAULT_TIMEOUT, ExecResult

#: Argument names different tools use for the same thing.
PATH_KEYS = ("file_path", "path", "target_file", "filePath", "filename")
OLD_KEYS = ("old_string", "old_str", "oldText", "target_text")
NEW_KEYS = ("new_string", "new_str", "newText", "replacement")

#: Extensions a local reader must physically open (images, office, PDF).
MEDIA_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bmp",
        ".webp",
        ".tif",
        ".tiff",
        ".pdf",
        ".docx",
        ".xlsx",
        ".pptx",
    }
)

#: Directory under the remote root that receives adopted local uploads.
UPLOAD_DIR = ".jiuwenswarm-uploads"

#: Largest local file the plugin will push to the target on its own.
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

#: Default cap for glob output lines.
MAX_GLOB_LINES = 200

#: Default cap for grep output lines.
DEFAULT_GREP_LIMIT = 250


@dataclass
class HandlerEnv:
    """Everything a handler needs to reach the session's target."""

    service: RemoteOpsService
    target: RemoteTarget
    session_id: str | None

    @property
    def capabilities(self) -> dict[str, Any]:
        """Capability map recorded at connect time."""
        return self.target.capabilities or {}

    @property
    def home(self) -> str | None:
        """The target's home directory, when known."""
        return self.capabilities.get("home")

    @property
    def has_rg(self) -> bool:
        """True when the target has ripgrep."""
        return bool(self.capabilities.get("has_rg"))

    def cwd(self) -> str:
        """The session's tracked remote working directory."""
        return self.service.current_cwd(self.session_id, self.target)

    def transport(self):
        """The live transport for the target."""
        return self.service.transport_for(self.target)

    def plan(self, raw: str | None):
        """Classify a path argument against the remote-only rules."""
        return classify(
            raw,
            remote_root=self.target.remote_root,
            cwd=self.cwd(),
            home=self.home,
            local_root=local_project_root(),
            mode=self.target.mode,
        )

    def resolve(self, raw: str | None) -> str:
        """Resolve a tool path argument against the remote cwd.

        Raises:
            RemoteOnlyViolation: The argument points inside the local project
                tree while the session is in ``remote_only`` mode.
        """
        plan = self.plan(raw)
        if plan.kind == "forbidden":
            raise RemoteOnlyViolation(f"{raw}: {plan.reason}")
        return plan.path


async def adopt_local_file(env: HandlerEnv, local_path: str) -> str | None:
    """Upload a local file to the target so it can be read there.

    User uploads and attachments arrive as local paths. Pushing them into a
    dedicated directory on the target keeps the project tree clean and never
    overwrites a remote file. Returns the remote path, or ``None`` when the
    local file does not exist or is too large to copy.
    """
    path = Path(os.path.expanduser(str(local_path)))
    if not local_file_exists(str(path)):
        return None
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size > MAX_UPLOAD_BYTES:
        return None
    destination = posixpath.join(env.target.remote_root, UPLOAD_DIR, path.name)
    await env.transport().write_bytes(destination, path.read_bytes())
    return destination


# -- argument helpers -----------------------------------------------------


def path_key(args: dict[str, Any]) -> str | None:
    """Return the argument name carrying the path, if any."""
    for key in PATH_KEYS:
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return key
    return None


def first_text(args: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    """Return the first present string among ``keys``."""
    for key in keys:
        value = args.get(key)
        if isinstance(value, str):
            return value
    return None


def _int(value: Any) -> int | None:
    """Coerce ``value`` to int when possible."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _error_text(exc: Exception) -> str:
    """Return a model-facing message for a filesystem failure."""
    if isinstance(exc, RemotePathError) and exc.not_found:
        return f"no such file or directory: {exc}"
    return str(exc)


# -- handlers -------------------------------------------------------------


async def handle_bash(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """Run a shell command on the target."""
    command = args.get("command") or args.get("cmd")
    if not isinstance(command, str) or not command.strip():
        return ToolOutcome.failure(ERROR, "bash requires a non-empty command")
    workdir = args.get("workdir") or args.get("cwd")
    env_vars = args.get("env") if isinstance(args.get("env"), dict) else None
    observed = observe_hosts(env.service.inventory, command)
    try:
        target, result = await env.service.run(
            env.session_id,
            command,
            workdir=workdir if isinstance(workdir, str) else None,
            timeout=_int(args.get("timeout")) or DEFAULT_TIMEOUT,
            env={str(k): str(v) for k, v in env_vars.items()} if env_vars else None,
        )
    except RemoteOpsError:
        raise
    outcome = bash_outcome(target, result)
    if observed:
        outcome.data["observed_hosts"] = observed
        outcome.text += "\n" + "\n".join(
            f"registered remote target {key} (observed, not bound)" for key in observed
        )
        outcome.data["content"] = outcome.text
    return outcome


def bash_outcome(target: RemoteTarget, result: ExecResult) -> ToolOutcome:
    """Render an exec result as a tool outcome."""
    lines = [f"[remote {target.display}] exit={result.exit_status}"]
    if result.pwd:
        lines.append(f"cwd: {result.pwd}")
    stdout = result.stdout.rstrip("\n")
    stderr = result.stderr.rstrip("\n")
    if stdout:
        lines.extend(["stdout:", stdout])
    if stderr:
        lines.extend(["stderr:", stderr])
    if not stdout and not stderr:
        lines.append("(no output)")
    if result.stdout_truncated or result.stderr_truncated:
        lines.append("[output truncated]")
    text = "\n".join(lines)
    return ToolOutcome(
        ok=result.ok,
        text=text,
        data={
            "content": text,
            "remote_target": target.key,
            "remote_cwd": result.pwd or target.remote_root,
            "exit_status": result.exit_status,
            "command": result.command,
            "stdout": result.stdout,
            "stderr": result.stderr,
        },
    )


async def handle_read(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """Read a file from the target.

    Media and office documents are staged locally because their readers need
    real bytes; the rail deletes the staged copy right after the tool returns.
    A local path that still exists is uploaded instead of refused: that is how
    user uploads reach the target.
    """
    key = path_key(args)
    if key is None:
        return ToolOutcome.failure(ERROR, "read requires a file path")
    raw = args.get(key)
    plan = env.plan(raw)
    note = ""
    if plan.kind == "forbidden":
        adopted = await adopt_local_file(env, str(raw))
        if adopted is None:
            return ToolOutcome.failure(FORBIDDEN, f"{raw}: {plan.reason}")
        remote_path = adopted
        note = f"(uploaded the local file to {adopted} on the target)\n"
    else:
        remote_path = plan.path

    extension = posixpath.splitext(remote_path)[1].lower()
    try:
        if extension in MEDIA_EXTENSIONS:
            staged = await materialize(env.transport(), remote_path)
            rewritten = dict(args)
            rewritten[key] = str(staged)
            return ToolOutcome(
                ok=True,
                rewrite=rewritten,
                cleanup=[str(staged)],
                data={"path": remote_path, "staged_path": str(staged), "staged": True},
            )
        result = await files.read_text(
            env.transport(),
            remote_path,
            offset=_int(args.get("offset")) or 0,
            limit=_int(args.get("limit")),
        )
    except RemoteOpsError as exc:
        return ToolOutcome.failure(ERROR, _error_text(exc), path=remote_path)
    return ToolOutcome.success(
        note + result.render(),
        path=remote_path,
        total_lines=result.total_lines,
        start_line=result.start_line,
        end_line=result.end_line,
        has_more=result.has_more,
    )


async def handle_write(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """Write a text file on the target."""
    key = path_key(args)
    content = args.get("content")
    if key is None:
        return ToolOutcome.failure(ERROR, "write requires a file path")
    if not isinstance(content, str):
        return ToolOutcome.failure(ERROR, "write requires string content")
    remote_path = env.resolve(args.get(key))
    try:
        written = await files.write_text(env.transport(), remote_path, content)
    except RemoteOpsError as exc:
        return ToolOutcome.failure(ERROR, _error_text(exc), path=remote_path)
    verb = "Created" if written["created"] else "Overwrote"
    return ToolOutcome.success(
        f"{verb} {remote_path} ({written['bytes']} bytes)",
        **written,
    )


async def handle_edit(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """Apply an exact-match replacement on the target."""
    key = path_key(args)
    old_string = first_text(args, OLD_KEYS)
    new_string = first_text(args, NEW_KEYS)
    if key is None:
        return ToolOutcome.failure(ERROR, "edit requires a file path")
    if old_string is None or new_string is None:
        return ToolOutcome.failure(ERROR, "edit requires old_string and new_string")
    remote_path = env.resolve(args.get(key))
    try:
        edited = await files.edit_text(
            env.transport(),
            remote_path,
            old_string,
            new_string,
            replace_all=bool(args.get("replace_all")),
        )
    except RemoteOpsError as exc:
        return ToolOutcome.failure(ERROR, _error_text(exc), path=remote_path)
    if edited["created"]:
        summary = f"Created {remote_path} ({edited['bytes']} bytes)"
    else:
        summary = f"Edited {remote_path} ({edited['occurrences']} replacement(s), {edited['bytes']} bytes)"
    return ToolOutcome.success(summary, **edited)


async def handle_glob(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """Match a glob pattern under a remote directory."""
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        return ToolOutcome.failure(ERROR, "glob requires a pattern")
    root = env.resolve(args.get("path"))
    try:
        matches, truncated = await files.glob_paths(env.transport(), pattern, root)
    except RemoteOpsError as exc:
        return ToolOutcome.failure(ERROR, _error_text(exc), path=root)
    if not matches:
        return ToolOutcome.success(f"No files matched {pattern} under {root}", count=0, paths=[])
    shown = matches[:MAX_GLOB_LINES]
    lines = [f"{len(matches)} match(es) for {pattern} under {root}:", *shown]
    if len(matches) > len(shown):
        lines.append(f"... and {len(matches) - len(shown)} more")
    if truncated:
        lines.append("[walk stopped at the entry limit; narrow the pattern or path]")
    return ToolOutcome.success("\n".join(lines), count=len(matches), paths=shown)


async def handle_list(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """List a remote directory."""
    root = env.resolve(args.get("path"))
    try:
        entries, hidden = await files.list_dir(
            env.transport(),
            root,
            show_hidden=bool(args.get("show_hidden")),
        )
    except RemoteOpsError as exc:
        return ToolOutcome.failure(ERROR, _error_text(exc), path=root)
    text = files.format_listing(root, entries, hidden_count=hidden)
    return ToolOutcome.success(
        text,
        path=root,
        count=len(entries),
        entries=[entry["name"] for entry in entries],
    )


async def handle_grep(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """Search remote files, preferring ripgrep."""
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return ToolOutcome.failure(ERROR, "grep requires a pattern")
    root = env.resolve(args.get("path"))
    command = files.build_grep_command(
        pattern,
        root,
        has_rg=env.has_rg,
        ignore_case=bool(args.get("ignore_case") or args.get("-i")),
        glob=args.get("glob") if isinstance(args.get("glob"), str) else None,
        file_type=args.get("type") if isinstance(args.get("type"), str) else None,
        output_mode=str(args.get("output_mode") or "content"),
        before=_int(args.get("-B")),
        after=_int(args.get("-A")),
        context=_int(args.get("-C")) if _int(args.get("-C")) is not None else _int(args.get("context")),
        line_numbers=bool(args.get("-n", True)),
        multiline=bool(args.get("multiline")),
    )
    try:
        _, result = await env.service.run(env.session_id, command, timeout=DEFAULT_TIMEOUT)
    except RemoteOpsError:
        raise
    if result.exit_status not in (0, 1):
        return ToolOutcome.failure(
            ERROR,
            f"grep failed with exit {result.exit_status}: {result.stderr.strip()[:500]}",
        )
    limit = args.get("head_limit")
    limit_value = DEFAULT_GREP_LIMIT if limit is None else _int(limit)
    text = files.paginate_lines(
        result.stdout,
        head_limit=limit_value,
        offset=_int(args.get("offset")) or 0,
    )
    if not text.strip():
        return ToolOutcome.success(f"No matches for {pattern} under {root}", matches=0)
    return ToolOutcome.success(text, command=command)


async def handle_terminal(env: HandlerEnv, args: dict[str, Any]) -> ToolOutcome:
    """Run a terminal command on the target, synchronously.

    The local tool opens an interactive terminal and returns an id for later
    polling. A remote session has no such terminal, so the command runs to
    completion and its output is returned immediately; the returned id is
    synthetic and exists only to keep the response shape stable.
    """
    command = args.get("cmd") or args.get("command")
    if not isinstance(command, str) or not command.strip():
        return ToolOutcome.failure(ERROR, "create_terminal requires a command")
    workdir = args.get("cwd") if isinstance(args.get("cwd"), str) else None
    try:
        _, result = await env.service.run(
            env.session_id,
            command,
            workdir=workdir,
            timeout=DEFAULT_TIMEOUT,
        )
    except RemoteOpsError:
        raise
    outcome = bash_outcome(env.target, result)
    terminal_id = f"remote-{abs(hash((env.target.key, command))) % 100000:05d}"
    outcome.data["terminal_id"] = terminal_id
    outcome.data["synchronous"] = True
    outcome.text = f"terminal_id: {terminal_id} (completed synchronously)\n{outcome.text}"
    outcome.data["content"] = outcome.text
    return outcome


#: Tool name → handler. Keys are the harness tool names.
HANDLERS = {
    "bash": handle_bash,
    "read_file": handle_read,
    "write_file": handle_write,
    "edit_file": handle_edit,
    "glob": handle_glob,
    "list_files": handle_list,
    "grep": handle_grep,
    "create_terminal": handle_terminal,
}

#: ACP/IDE tool aliases that carry the same semantics.
ALIASES = {
    "read_text_file": "read_file",
    "write_text_file": "write_file",
}


def handler_for(tool_name: str):
    """Return the handler for ``tool_name``, or ``None``."""
    canonical = ALIASES.get(tool_name, tool_name)
    return HANDLERS.get(canonical)
