# Repository Guidelines

## Project Structure

JiuwenSwarm is a multi-agent collaboration system; the Python package is published as `workswarm`.

- `jiuwenswarm/agents/`: agents and Harness; `server/`, `gateway/`: services and access layer; `channels/`: per-channel entry points.
- `jiuwenswarm/channels/web/frontend/`: React, TypeScript, Vite frontend; static assets live in `src/assets/` and `public/`.
- `jiuwenbox/`: sandbox; `sdks/`: Python/TypeScript SDKs; `packages/jiuwenswarm-tui/`: TUI package.
- `tests/`: unit, integration and system tests; `scripts/`: development and build scripts; `docs/`, `deploy/`: documentation and deployment configs; `jiuwenswarm/resources/`: runtime configuration templates.

## Install, Run and Build

Use Python 3.11–3.14 and `uv`, executed from the repository root:

```bash
uv sync                          # install dependencies; includes test and dev tools by default
source .venv/bin/activate         # on Windows use .venv\Scripts\activate
export PYTHONPATH=.:$PYTHONPATH    # set source path in POSIX environments
make init                        # initialize ~/.jiuwenswarm
make start-debug-rebuild          # build the frontend and start debug services
make start-debug                  # reuse an existing frontend build
make stop                        # stop debug services
make build                       # build wheel/sdist
```

For standalone frontend development, enter the frontend directory and run `npm ci`, `npm run dev`; `npm run build` runs the TypeScript compilation and the Vite build.

## Local Dev Environment & Known Pitfalls (session record 2026-12)

### Repository & branches

- This local clone comes from `https://github.com/ehenry7/jiuwenswarm-local` (public; anonymous clone/pull works; pushing requires a token or SSH key).
- The remote `local/combined` history was rewritten once (squashed root commit `f32228f` -> `80d5d21`; the old and new commits share no common ancestor), so `git pull/merge` cannot reconcile them — only `git fetch` followed by `git reset --hard origin/local/combined` works. A backup ref `backup/pre-update-f32228f` was kept at the time. The current working branch is `local/0.2.10-local`.

### Local run/stop scripts & ports

- Added by remote commit `80d5d21`: `run.bat` / `stop.bat` -> `scripts\start-backend-frontend.ps1` / `scripts\stop.ps1`; also `scripts\start-custom.ps1` and `scripts\force-stop.ps1`.
- Custom ports (deliberately offset from the default installation): frontend 6173, web channel 29000, agent server 28092, gateway 29001, openai proxy 19527; isolated data dir `<repo>\.jiuwenswarm-data`; logs under `scripts\logs\` (`running_pids.json` records PIDs).
- `stop.ps1` / `force-stop.ps1` only kill the custom ports above and never touch the default ports 5173/18092/19000/19001/9527.
- Fixed: the start scripts used to hardcode `C:\JiuwenSrc`; they now derive the repo root from `$PSScriptRoot` (`run.bat`/`stop.bat` use `%~dp0`), so they work from a clone at any path. The backend prefers `<repo>\.venv\Scripts\python.exe` and falls back to `python` when absent.

### Startup prerequisites

- Two typical first-run startup failures: the backend raises `ModuleNotFoundError: No module named 'portalocker'` (Python deps not installed) and the frontend raises `'vite' is not recognized` (frontend deps not installed). Run `uv sync` at the repo root first, then `npm install` in `jiuwenswarm\channels\web\frontend`.

### Corporate proxy TLS interception (proxyuk.huawei.com:8080)

- The corporate gateway replaces HTTPS certificates (Huawei Web Secure Internet Gateway CA); Node and uv do not trust the Windows cert store by default:
  - **npm** fails with `SELF_SIGNED_CERT_IN_CHAIN`: the gateway certificate chain was exported to `C:\Users\h00569653\.npm-corporate-ca.pem`, and `~\.npmrc` sets `cafile=C:\Users\h00569653\.npm-corporate-ca.pem`.
  - **uv** fails with `invalid peer certificate: UnknownIssuer` when downloading from github.com (e.g. python-build-standalone): setting `UV_NATIVE_TLS=true` (newer uv recommends `UV_SYSTEM_CERTS` instead) fixes it; PyPI downloads were never affected.
  - PowerShell uses the Windows cert store and needs no extra configuration. `NO_PROXY` already covers `.huawei.com`, localhost, etc.

### Windows packaging (build-exe)

- `scripts\build-exe.ps1` must run with `UV_NATIVE_TLS=true` (uv downloads Python 3.11); pipeline: uv sync (`--extra dev --extra cua`) -> Vite frontend build -> PyInstaller -> frozen-bundle verification (JiuwenMemory / A2UI / RSI / Computer Use / GitCode CLI / Playwright) -> Node.js and uv runtime bundling -> Inno Setup 7 installer.
- This machine has no code-signing certificate, so signing is skipped automatically (output is for local testing only). `scripts\build-exe.bat` ends with `pause` and is unsuitable for unattended runs; use `build-exe.ps1` for that.
- Build artifact from 2026-12-03: `dist\WorkSwarm-0.2.9-windows.exe`, 454.3 MB, SHA-256 `4F3237A836B9B38CD3C40001E033751144DC6EC58A6CC4CBACB35468DF0EB659`.

### Local toolchain versions

- Python 3.12.10 (satisfies `requires-python >=3.11,<3.15`), uv 0.12.5, node v22.13.0, npm 10.9.2.

## Code Style and Naming

Python uses four-space indentation, `snake_case` functions and modules, `PascalCase` classes; declare parameter types, prefer `X | None` and `list[X]`. Comments are in English, docstrings follow the Google style; keep trailing commas in multi-line parameters, avoid the walrus operator and dynamic `**kwargs` expansion.

The frontend follows `.prettierrc.cjs`: two spaces, single quotes, semicolons, 120 columns; components use `PascalCase`. The repository configures Ruff, Pylint, mypy, ESLint and Prettier, but local collaboration rules forbid running formatters and static analysis tools. Keep the existing style at the modification site.

## Testing Requirements

Use pytest, pytest-asyncio, pytest-mock and pytest-cov. New tests are pure functions, files named `test_*.py` or `*_test.py`, functions named `test_*`; cover normal, failure and regression paths.

- `make test-unit`: runs `tests/unit_tests/`; `make test-integration`: runs `tests/integration/`.
- `make test`: runs the full test suite; `uv run pytest tests/path/test_example.py`: targeted verification.
- pytest generates terminal, `htmlcov/` and `coverage.xml` reports by default; `TESTING.md` sets an overall goal of 80%, with no enforced threshold in the current configuration.
- The frontend uses the Node test runner; pick `npm run test:<feature>` per `package.json`, e.g. `npm run test:a4p-settings`.

## Commits and Pull Requests

Recent history is dominated by `feat(scope): ...`, `fix(scope): ...`, `refactor(scope): ...`. New commits use concise English Conventional Commits, e.g. `fix(gateway): preserve session order`.

PRs target `develop`, follow the `.gitcode/` template, describe the problem, the change and test results, and link issues (e.g. `Closes #123`); UI changes attach screenshots or recordings, behavior changes sync documentation. Commit only files related to the current task.

Reviewer and merger assignment plus Feishu notifications are configured by `CODEREVIEWER`, `COMMITTER` and `USER.json` at the repository root; see `.claude/rules/ownership-files.md` for format and constraints.

## Runtime Data Locations

When investigating a session's behavior (trajectories, tool calls, team state), read data directly from these locations instead of repeatedly searching source code or the home directory.

- **Data root `<root>`**: the `JIUWENSWARM_DATA_DIR` environment variable; when unset, `.jiuwenswarm` under `JIUWENSWARM_HOME` (user home directory by default). Path resolution is centralized in `jiuwenswarm/common/utils.py` (`get_user_workspace_dir()` / `get_agent_root_dir()` / `get_agent_sessions_dir()` / `get_runtime_state_path()` etc.); all new paths must go through these functions.
- **Session trajectories** `<root>/agent/sessions/<session_id>/`:
  - `metadata.json`: session-level facts such as `mode`, `team_name`, `session_team_dispatch_mode` (autonomous / scheduled), `model_selection`, `work_mode`.
  - `history.jsonl`: one event per line. `chat.tool_call` carries `tool_call.arguments` and `reasoning_content`; the `rendered_result` of `chat.tool_result` is the tool output text the model actually saw; also `team.task` (kanban events), `context.usage`, `chat.final`.
  - Archived sessions live in `<root>/agent/sessions_archived/`.
- **Session runtime state** `<root>/config/runtime_state/<session_id>.yaml` (current model, available models, language, git context); `<session_id>.<digest>.skill-retrieval.json` in the same directory is the skill retrieval budget snapshot.
- **Team data** `<root>/.agent_teams/`:
  - `team.db`: member rosters, tasks and messages of all teams (SQLite, maintained by agent-core `openjiuwen.agent_teams`).
  - `<team_name>/` (web sessions default to `jiuwen_team_<session_id>`): `sessions/<session_id>/tasks/task-*.md` task bodies; `team-workspace/prompts/` holds all system prompts and tool descriptions materialized at `build_team` time (`system/`, `tool/<domain>/`, `tool/fragments/`, `tool/tool.param.<lang>.md`), **not filtered by dispatch_mode** — members can read them with file tools; `team-workspace/artifacts/` deliverables; `workspaces/<member>_workspace/` member-private workspaces.
- **Logs** `<root>/agent/.logs/`: `agent_server.log` (agents / server), `gateway.log`, `full.log` (aggregate), `context_usage.jsonl`, time-rotated to `*_YYYYMMDD_HHMMSS.log`; openjiuwen core logs are at `<root>/logs/jiuwen.log` and `jiuwen_details.log`. The gateway log directory can be set separately via `AGENTOS_GATEWAY_LOG_DIR`.
- **Observability trajectory store** (when `trajectory_ui.enabled` is on): one SQLite per session under `<root>/.trace/`; see `jiuwenswarm/observability/config.py` for path resolution.

Quickly locate every artifact of one session:

```bash
grep -rl "<session_id>" "<root>/agent/sessions" "<root>/config/runtime_state" "<root>/agent/.logs"
```

## Configuration and Agent Collaboration

Always communicate in English. Read the `AGENTS.md` inside a subdirectory before modifying it, and also obey the local constraints of `AGENTS.local.md`. Do not commit API keys, real `.env` files, run logs or coverage artifacts; put configuration templates in `resources/`. When working with files and processes, account for Windows, macOS and Linux.


## AI Coding Flow and Documentation Assets

Project-level skills live in `.agents/skills/`; read them according to the current task phase:

- `jw-coding-flow`: the flow entry point for requirements, design, development, review and delivery.
- `jw-design`: requirement analysis, architecture/feature proposals, dated review and the design lifecycle.
- `jw-dev`: implementation, behavior tests, contract sync, and feature / bugfix development memory.
- `jw-review`: the unified code review entry point; per JiuwenSwarm technical direction, module AGENTS/specs and protocol basis, focusing on behavior differences of the workspace, commits or branches and cross-channel impact, performing evidence checks and review handoffs; not limited to PR scenarios.
- `jw-testing`: independently writes test-handover materials, output locally to `designs/testing/`, not entering the design index.
- `project-maintainer`: maintains the project knowledge base on demand.

The actual assets live under `.agents/agent-docs/` in `designs/`, `specs/`, `features/`, `bugfix/`.
New designs use `D-YYYYMMDD-HHMM-<slug>`; features / bugfixes use `F_` / `B_` plus `YYYYMMDD_HHMM` and a topic.
Times use Asia/Singapore, precise to the minute; historical numbering is not adjusted. Modules use real repository-relative paths; cross-repository modules keep full paths.
See each skill for flows, templates and indexing tools; existing and migrated designs enter via `.agents/agent-docs/designs/README.md`.
Core low-level designs/specs continue to be maintained in core and are not copied into this repository due to dependencies. Commits, pushes and PRs follow the existing authorization rules.


## D / F / B / S Documentation Conventions

The documentation root is `.agents/agent-docs/`; see `.agents/skills/jw-design/references/document-metadata.md` for metadata, author and indexing rules.

| Type | Purpose | Location |
|---|---|---|
| D | Pre-development proposals, trade-offs and real review/confirmation | `designs/proposals/` -> `active/` -> `archive/`, keeping the D/SDD identifier |
| F | Actual implementation, development decisions, design deviations, verification and leftovers | new files go directly to `features/F_YYYYMMDD_HHMM_<slug>.md`; no per-module subdirectories anymore |
| B | Failure symptoms, root cause, fix decisions and regression evidence | `bugfix/<module>/B_YYYYMMDD_HHMM_<slug>.md` |
| S | Currently effective contracts, interfaces, states and invariants | `specs/<module>/S_NN_<slug>.md`, reusing existing numbers |

Managed documents (including descriptions and generated indexes) must have YAML frontmatter. `author` uses the Git user.name valid in the repository at creation time, `author_email` the corresponding user.email; subsequent ordinary edits do not overwrite the original author.
The `owner` field is no longer used; the historical owner is the author — when migrating, keep the original value as author, without loss or override by Git-inferred values. Only when both the original owner/author are absent and cannot be reliably traced, state null with an author_note; template placeholders are filled by tooling at creation time.
F/B must explicitly declare designs: with a D, fill the full identifier list; without an independent D, fill [] and write a design_note; use null with an explanation for historical cases pending verification.
modules/files record the actual modules and code scope; do not use the author to express long-term maintenance rights, and do not treat historical designs as facts of the current implementation.
After writing, modifying or migrating documents, automatically run within this task:

```bash
python .agents/skills/jw-design/scripts/sync_documents.py --document <path-of-the-new-document>
```

Initialize the environment per this repository's requirements before running Python; omit --document when only refreshing indexes. The tool maintains the root master index and the D/F/B/S category indexes; with F flattened, locate entries via author, module, file and linked D — do not edit indexes manually.
This sync is a writing wrap-up; it installs no watcher/Git hook and authorizes no commit; keep candidates read-only during the review phase. Test-handover materials remain managed independently by jw-testing and do not enter the formal index.
