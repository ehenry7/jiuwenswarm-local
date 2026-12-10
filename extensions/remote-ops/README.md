# Remote Ops

A classic JiuwenSwarm plugin that binds one session to one remote machine. Once a
session is bound, the agent's normal tools keep their names and schemas, but the
work happens on the target:

- `bash` runs over SSH on the target.
- `read_file`, `write_file`, `edit_file`, `glob`, `grep`, `list_files` operate on
  the target filesystem through SFTP or remote `rg`/`grep`/`find`.
- `create_terminal` opens a PTY on the target.

`remote_only` (default) means project files are **never** mirrored to the local
disk. Local copies of project paths are refused with `[REMOTE_ONLY]`; the only
bytes that ever land locally are the temporary copies that read-only host tools
(image, PDF, DOCX, XLSX, PPTX readers, `send_file_to_user`) physically require,
and those are deleted immediately afterwards.

## Layout

```
remote-ops/
  manifest.json                  2 tools, 2 rails
  tools/
    remote_connect.py            remote_connect: connect + register + bind
    remote_targets.py            remote_targets: list / bind / forget
  rails/
    remote_ops_rail.py           routes and substitutes tool calls
    remote_context_rail.py       injects the target's project instructions
  core/
    reference.py target.py state.py inventory.py credentials.py hosts.py
    transport.py service.py shell.py text.py safety.py
    paths.py files.py outcome.py handlers.py guards.py materialize.py routing.py
  tests/                         250 pytest cases, no network access
```

## How the interception works

`RemoteOpsRail` implements `before_tool_call`. For a routed tool it sets
`ctx.extra["_skip_tool"]` together with `ctx.inputs.tool_result` and
`ctx.inputs.tool_msg`, so the harness returns the substituted result and never
runs the original tool. Read-only tools whose signatures demand a local path get
their arguments rewritten (`ctx.inputs.tool_args`) to a staged copy, and
`after_tool_call` deletes that copy.

Because `_skip_tool` also bypasses `bash_tool_safety`, the rail re-runs
`_check_command_safety` itself before sending anything to the target.

## Lane routing for `bash`

A command is executed locally when the first executable token resolves to a
script under an agent-owned directory (`skills/`, `plugins/`, `mcp/`, `memory/`,
`todo/`) or when the command starts with `@local ` (the prefix is stripped).
Everything else runs on the target. The local path list can be extended with
`JIUWENSWARM_REMOTE_OPS_LOCAL_PATHS`.

## State and credentials

- Inventory: `<agent workspace>/.remote_ops/remote_targets.json`
  (`JIUWENSWARM_REMOTE_OPS_DIR` overrides the directory).
- Observed hosts (`ssh`, `scp`, `sftp`, `rsync` targets found in local-lane
  commands) are recorded with `status: observed`. They never steal the session
  binding; the user binds them explicitly.
- Passwords are stored through the host `CredentialStore` (encrypted at rest) and
  referenced from the inventory by name. `JIUWENSWARM_REMOTE_OPS_NO_VAULT=1`
  disables persistence.

## Project instructions

`RemoteContextRail` reads the first of `AGENTS.md`, `agent.md`, `claude.md` from
the target's project root (then `docs/`, `.github/`) and publishes it as a prompt
section just below the local `project.instructions` section. This replaces the
harness rail that only looks at the local working directory.

## Tests

```
.venv/Scripts/python.exe -m pytest extensions/remote-ops/tests -q -p no:cacheprovider --no-cov
```

265 cases. Transport-level tests use `tests/fakes.py::FakeTransport`; no socket
is opened and no real host is required. `tests/test_install.py` exercises the
real upload path — `import_plugin_package_checked` followed by
`install_plugin_package` — against a throwaway workspace produced by replacing
`extension_package_manager.get_agent_workspace_dir`, so the developer's own
data directory is never touched.

## Limits

- POSIX targets only. A Windows target fails at capability probing.
- `powershell` and `cmd` tool calls are refused in `remote_only` mode.
- Team and sub-agent modes are not verified to inherit these rails.
- The built-in file explorer and diff panel read local files, so they show
  nothing useful in `remote_only`; the target list lives in Settings.
- A skill that manipulates project files by local path will not work in this
  mode. Instruction-only skills are unaffected.
- `import_plugin_package` copies the package directory verbatim, so build any
  release archive from a clean tree: `__pycache__` and `tests/` are copied as-is.
