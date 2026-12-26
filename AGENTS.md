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

## Local Dev Environment, Branch Model and Session Record (2026-12)

This section is the accumulated knowledge of every `jiuwenSrc` WORK-tab session. Read it before touching branches, ports, scripts or builds.

### Remotes

- `origin` = `https://github.com/ehenry7/jiuwenswarm-local` (public; anonymous clone/pull works; pushing needs a token or SSH key).
- `upstream` = a **local clone** of the openJiuwen sources at `C:\Users\h00569653\Desktop\Work\openJiuwen-ai\jiuwenswarm`; the 0.2.9/0.2.10 source drops for all modules live beside it in `C:\Users\h00569653\Desktop\Work\openJiuwen-ai\`. Use `upstream/develop` for contribution work and `git diff upstream/develop..HEAD` to see local delta.
- The `origin` history was rewritten twice: `local/combined` is a squashed root (`f32228f` -> `80d5d21`, no common ancestor — only `git fetch` + `git reset --hard origin/local/combined` reconciles them; backup ref `backup/pre-update-f32228f`), and every remote branch is now a **3-commit squashed snapshot with zero shared history** against this local line.

### Pushing: expect transport limits

- Pushing a real local branch to `origin` means uploading full history from the upstream root — **~346 MB** including pre-LFS video blobs. Through the corporate proxy this resets mid-upload (`curl 55 Send failure: Connection was reset`) even with `http.postBuffer=500MB` and hardened transport. SSH transport is the first fallback, the squashed single-commit push (as done for 0.2.9) is the last.
- Keep pushes small and single-purpose; a chunked push that keeps failing should be abandoned quickly rather than retried with the same shape.

### Branch and worktree layout

Worktrees live under `.worktrees/<name>`; nothing outside the repo directory.

| Branch | Purpose | Notes |
|---|---|---|
| `local/0.2.9-original` | upstream 0.2.9 snapshot | tracks `origin/local/combined` |
| `local/0.2.9-local` | our changes on 0.2.9 | squashed |
| `local/0.2.10-local` | our changes on 0.2.10 | integration branch; `68c7083a8` after the shell-routing merge |
| `feat/deterministic-shell-routing` | quoting/shell fix + marketplace work | fast-forward merged into `local/0.2.10-local` |
| `local/remote-ops-live` | remote-ops plugin packages | worktree `.worktrees/remote-ops-live`; `extensions/` only |
| `local/apps-code-consultant` | Apps / code-consultant work | worktree `.worktrees/apps-code-consultant` |
| `feature/appearance-font-scale` | upstream contribution PR | worktree `.worktrees/appearance-font-scale`, based on `upstream/develop`, ahead 2 |
| `feat/acp-codeagent-autodetect` | CodeAgent harness over ACP | current HEAD while that work lands |
| `backup/pre-update-f32228f` | pre-rewrite snapshot | never delete |

- The main checkout must stay clean of the remote-ops plugin and the upstream-contribution work; they live only in their own worktrees and branches. Example apps were deliberately removed from the main line (`a9c440096`); `apps/` in the working tree is a local, untracked materialization.
- Prune aggressively: branches verified `ahead=0` against the main line, or carrying a patch-id identical to a main-line commit, were deleted together with their stale worktrees. `git worktree remove` fails with `Filename too long` on Windows for trees with a large `node_modules` (path > 260 chars) — delete the directory, then `git worktree prune`.

### Local version scheme

- One authoritative source: `pyproject.toml [project].version`. `scripts/build_config.py --sync` propagates it to `packages/jiuwenswarm-tui/pyproject.toml`, `jiuwenswarm/common/_build_config.py` and the lockfile.
- Scheme is `<upstream git version>+h<N>` — the base tracks the upstream tag, `h<N>` is a local revision counter bumped on every commit (currently `0.2.10+h2`). Dashed rendering `0.2.10-h2` survives only as `display_version` for window titles and installer/DMG names.
- `get_runtime_version()` returns the canonical `+` form (an internal `+`→`-` rewrite was removed, which also fixed two silently failing `test_version.py` cases); `jiuwenswarm/common/version.py` must never contain the literal version.
- When a version change does not appear in the UI, check three layers in order: the source constants (`pyproject.toml` plus the generated consumers — editing the version alone leaves them stale), the editable install's metadata (a leftover `workswarm.egg-info` shadows `dist-info` because the repo root is on `sys.path`), and the long-running process that resolved the value at import. A restart fixes only the third and hides a stale-metadata bug, which is why this recurs.

### Rebasing onto a new upstream release

- Done twice already (0.2.9, then 0.2.10). The recipe: clone every module of the new upstream tag into `C:\Users\h00569653\Desktop\Work\openJiuwen-ai\`, compute the upstream diff between the old and new tag, apply it to our tree, then re-apply our local delta on top. Keeping the local changes on their own branch (`local/0.2.9-original` = pristine snapshot, `local/0.2.9-local` = squash of our changes) is what makes the next re-apply cheap.
- Artefacts from the 0.2.10 run are still at the repo root and are inputs, not junk: `local.patch` (our full delta), `local_delta_part1..4.txt`, `conflicts.txt` + `categorize_conflicts.py` / `check_containment.py`, `uvlock-0210.txt` + `extract_lock.py`, `i18n_diff_en.txt` + `diff_i18n_keys.py` / `merge_i18n.py` / `verify_i18n.py`, `releases.txt` / `org_repos.txt` / `pypi_urls.txt` from the release survey. Reuse the scripts instead of re-deriving the diff by hand.

### Upstream contribution workflow

- Contribute through a fork/PR against `upstream` `develop`, never from the local integration branch.
- Method that worked: locate a feature buried in a squashed commit with `git log -S<symbol>`, confirm diff direction with `git diff upstream/develop..HEAD` before drawing conclusions, then re-implement the slice on a fresh `upstream/develop` worktree; split an independent claim (e.g. the 200% font-size ceiling) into its own commit so reviewers can accept or reject it as a unit.

### Local run/stop scripts & ports

- Added by remote commit `80d5d21`: `run.bat` / `stop.bat` -> `scripts\start-backend-frontend.ps1` / `scripts\stop.ps1`; also `scripts\start-custom.ps1` and `scripts\force-stop.ps1`.
- Custom ports (deliberately offset from the default installation): frontend 6173, web channel 29000, agent server 28092, gateway 29001, openai proxy 19527; isolated data dir `<repo>\.jiuwenswarm-data`; logs under `scripts\logs\` (`running_pids.json` records PIDs).
- `stop.ps1` / `force-stop.ps1` only kill the custom ports above and never touch the default ports 5173/18092/19000/19001/9527.
- Fixed: the start scripts used to hardcode `C:\JiuwenSrc`; they now derive the repo root from `$PSScriptRoot` (`run.bat`/`stop.bat` use `%~dp0`), so they work from a clone at any path. The backend prefers `<repo>\.venv\Scripts\python.exe` and falls back to `python` when absent.

### Startup prerequisites and false alarms

- Two typical first-run startup failures: the backend raises `ModuleNotFoundError: No module named 'portalocker'` (Python deps not installed) and the frontend raises `'vite' is not recognized` (frontend deps not installed). Run `uv sync` at the repo root first, then `npm install` in `jiuwenswarm\channels\web\frontend`.
- `Waiting for services to start... Frontend (Vite) (port 6173) : not responding` is a **false negative** caused by the corporate proxy: all three services can be healthy while the script's own probe goes through the proxy. `scripts\start-backend-frontend.ps1` therefore sets `NO_PROXY=localhost,127.0.0.1,.huawei.com` before probing.
- A fresh clone/frontend install can fail with `Failed to resolve import "oidc-client-ts" from src/auth/manager/federation.ts` because the dependency is missing from `package.json`; add it rather than deleting the import.
- `stop.ps1` is a hard kill (`taskkill /T /F`) of whatever listens on the custom ports — no graceful shutdown, no flush. With sessions running, drain first, then stop, then start; `scripts\restart.ps1` is the wrapper for that.
- When `start.bat` runs, configuration lives in the isolated `<repo>\.jiuwenswarm-data\config` (`config.yaml`, `runtime_state\`, logs), never in `%USERPROFILE%\.jiuwenswarm`.

### `make` on Windows

- `make` is not on PATH by default; the Makefile targets are one-line wrappers, so `uv run jiuwenswarm-stop` / `jiuwenswarm-start debug` reach the same code.
- GnuWin32 make 3.81 (`make --version`) is what ends up on PATH, and it runs recipes through `cmd` or Git Bash depending on the line. Two real failures were fixed in the Makefile: `'test' is not recognized` (a POSIX `test` guard leaking into `cmd`) and `/usr/bin/bash: -c: syntax error near unexpected token '('` (a `cmd`-style `if exist` block executed by bash). Write Makefile recipes so they are valid under both shells, or call a `.ps1` explicitly.
- `make exe` builds the Windows executable from source; it runs `scripts\build-exe.ps1` with `NOSIGN=1 REQUIRE_SIGNING=0` through Git Bash (`%TEMP%\make_exe_run.log` holds the log).

### Corporate proxy TLS interception (proxyuk.huawei.com:8080)

- The corporate gateway replaces HTTPS certificates (Huawei Web Secure Internet Gateway CA); Node and uv do not trust the Windows cert store by default:
  - **npm** fails with `SELF_SIGNED_CERT_IN_CHAIN`: the gateway certificate chain was exported to `C:\Users\h00569653\.npm-corporate-ca.pem`, and `~\.npmrc` sets `cafile=C:\Users\h00569653\.npm-corporate-ca.pem`.
  - **uv** fails with `invalid peer certificate: UnknownIssuer` when downloading from github.com (e.g. python-build-standalone): setting `UV_NATIVE_TLS=true` (newer uv recommends `UV_SYSTEM_CERTS` instead) fixes it; PyPI downloads were never affected.
  - **PowerShell** uses the Windows cert store and needs no extra configuration. `NO_PROXY` already covers `.huawei.com`, localhost, etc.
- **Python** (`requests`, marketplace downloads, `httpx`) uses certifi, not the Windows store, so every external marketplace call failed inside the corporate network. The fix (branch `fix/corporate-tls-trust`, patch now in the main line as `ea26f69f6`) bridges the Windows store into certifi via `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` instead of disabling verification. Verify a suspicious endpoint with `curl --ssl-no-revoke` before concluding the network is down — it uses the Windows store and proves reachability.
- Diagnose in this order: TLS trust (above) -> proxy env -> endpoint availability. An empty marketplace with `errors: {}` and a healthy endpoint is almost always trust, not connectivity.

### Windows packaging (build-exe)

- `scripts\build-exe.ps1` must run with `UV_NATIVE_TLS=true` (uv downloads Python 3.11); pipeline: uv sync (`--extra dev --extra cua`) -> Vite frontend build -> PyInstaller -> frozen-bundle verification (JiuwenMemory / A2UI / RSI / Computer Use / GitCode CLI / Playwright) -> Node.js and uv runtime bundling -> Inno Setup 7 installer.
- This machine has no code-signing certificate, so signing is skipped automatically (output is for local testing only). `scripts\build-exe.bat` ends with `pause` and is unsuitable for unattended runs; use `build-exe.ps1` for that.
- Build artifact from 2026-12-03: `dist\WorkSwarm-0.2.9-windows.exe`, 454.3 MB, SHA-256 `4F3237A836B9B38CD3C40001E033751144DC6EC58A6CC4CBACB35468DF0EB659`.

### Windows shell and quoting rules (read before writing any command)

The recurring "quoting issues" are not a quoting problem: the `bash` tool does not guarantee bash. On Windows, `shell_type=auto` guesses the shell by regex and **defaults to `cmd`**, so every quoting rule changes underneath the model mid-session. Session rules that must be followed:

- Any script longer than a few lines: `write_file` first, then run the file — never a heredoc.
- Any remote work: `ssh host bash -s < local_script.sh`, never an inline `ssh host "cmd"`.
- Never rely on `shell_type=auto` for anything containing `2>/dev/null`, `$(`, single quotes or newlines; pass `shell_type` explicitly.
- The deterministic fix is `jiuwenswarm/server/runtime/shell_policy.py` (commit `a85866a15`, 58-test suite in `tests/unit_tests/server/runtime/test_shell_policy.py`): explicit-`powershell -Command` routing, deterministic `AUTO` resolution, and an oversized-command transport for payloads past the cmd-length limit. It is wired through `jiuwenswarm/server/jiuwenmate/bash_runtime.py` and `jiuwenswarm/server/runtime/agent_adapter/sysop_builder.py`.

### Locally added capabilities

These are ours, not upstream; treat them as the reference when a session asks for "the fix we made".

| Area | Where | Key facts |
|---|---|---|
| Gateway forwarding queue full | `jiuwenswarm/server/supervisor/runtime_supervisor.py` | The error comes from `_queue_forward` rejecting a frame on `asyncio.Queue(maxsize=_FORWARD_QUEUE_SIZE)` — not from the Gateway/WebSocket. Prove the WS is healthy by the **absence** of `slow Gateway send` / `Gateway forwarding timed out`, then attribute saturation to the supervisor→worker IPC write path (`forward_queued`, `forward_receipts`). Per-frame receipts must never be awaited inline on the single forward writer; a dedicated sender task preserves one-receipt-per-frame. Tests: `tests/unit_tests/agentserver/test_supervisor_forwarding.py`. |
| 429 / transient retry | `jiuwenswarm/agents/harness/common/rails/execution_guard/transient_retry_rail.py` | `TransientRetryRail(ModelAnomalyDetectionRail)` lets openjiuwen classify first, then widens three refusals. Config under `execution_guard.model_anomaly_detection_rail` in `jiuwenswarm/resources/config.yaml`: `max_retry_after_seconds` (60), `retry_429_ignore_quota_text` (false), `transient_retry_scope` (invoke). Built via `from_config()` in `interface_deep.py` and `agents/swarm/providers/member_rails.py`. |
| Marketplace translation | `jiuwenswarm/server/handlers/marketplace_translation.py`, `jiuwenswarm/server/runtime/marketplace/translation.py`, `jiuwenswarm/channels/web/frontend/src/features/marketplaceTranslation/` | RPC `marketplace.translate` (`ReqMethod.MARKETPLACE_TRANSLATE`). Only `display_name` / `short_desc` / `detail_desc` / tags are translated — `name`, `asset_id`, `version` never are. Responses carry `partial` + `untranslated` when quota truncated the batch, so the client retries only what is missing; `TRANSLATION_UNAVAILABLE` surfaces as "Translation paused" with a 60 s auto-resume, and the status resets on tab leave. The translator model is selectable (Settings → Appearance / Agent), the cache is shared per AgentServer. Surfaces covered: Connector/Plugin, Skills, Experts (all three Expert Management tabs) and App Market (`953324ddd`). |
| Remote-ops plugin | `extensions/remote-ops/`, `extensions/remote_ops_ui/` on `local/remote-ops-live` | Classic plugin + system-plugin UI package. `remote_connect` binds a session to `user@host[:port]`, default mode `remote_only` (files stay on the host, nothing is mirrored), registration is automatic, and `RemoteOpsRail` intercepts the `bash` tool so work runs remotely and the local repo is untouched. SFTP file tools (`write_file` / `read_file` / glob / stat / remove) work over the same transport. Target store: `<data-root>/agent/workspace/.remote_ops/remote_targets.json`; UI section "Remote targets" in Settings. Notes worth keeping: asyncssh `SFTPNoSuchFile` derives from `SFTPError`, **not** `OSError`, so every filesystem `except OSError` must also catch `asyncssh.SFTPError`; gateway-side Settings renders have no agent context, so `get_workspace()` returning `None` must fall back to `get_agent_workspace_dir()`; the glob walker's 20 000-entry cap must say so even on zero matches. |
| Apps platform | `jiuwenswarm/extensions/app_market/` | An App is a web front end plus a manifest (`apps/<app_id>/manifest.json`, `run_type` static or managed), run as an instance on an allocated port. The market only injects env (`PORT`, `WORKSWARM_STATUS_TOKEN`, `WORKSWARM_GATEWAY_API_URL`, `WORKSWARM_APP_PROJECT_ID`) and supervises: the app must answer `GET /_workswarm/status` within 30 s and accept `POST /_workswarm/shutdown`; the page talks to the Gateway itself over WebSocket. Apps are built and published with the built-in `workswarm-app-builder` skill (`references/` + `scripts/publish.mjs`). `package_type: application` in `extension.yaml` is a different thing (a server-side plugin). |
| Code consultant app | `apps/code-consultant/` on `local/apps-code-consultant` | Deterministic facts layer (git status/diff, `compile()`, ruff + mypy scoped to changed files) plus a no-tools model review, then every finding is re-verified against the real file/line; a critic session attacks the draft. `scripts/gate.py` installs a pre-commit gate that blocks only on a `block` verdict with a located `high` finding or a non-compiling changed Python file. mypy needs `--follow-imports=silent` plus a changed-file filter (3 609 diagnostics in 80 s → 15 in 8 s); a hook needs `git diff --cached`. Example apps stay off the main line (`a9c440096`); run one locally with `git archive <branch> apps/<app> | tar -x -C .tmp/app-run` and repoint the manifest `work_dir`. |
| CodeAgent over ACP | `jiuwenswarm/agents/harness/codeagent/`, `scripts/codeagent_claude_sdk_shim.py` | ACP works inbound (`jiuwenswarm-acp`, Gateway at `ws://127.0.0.1:19001/acp`, see `docs/en/ACP_Client_Config.md`) and outbound (`acp_agents` profiles + `acp_chat`; the profile mapping must be non-empty or the tool never appears). Three commits: `2a940f7c7` auto-detects an installed `codeagent` CLI as an `acp_agents` profile, `73b791c4b` can run CodeAgent as a fake `claude_agent_sdk` (install/uninstall, only when the real SDK is absent), `bc083e2c7` adds the real `codeagent` harness provider over ACP. |
| Model settings: duplicate and bulk install | `jiuwenswarm/channels/web/frontend/src/features/settings/modules/models/` | "Duplicate" copies a model resource and renames it `<name> (copy)` via `models.upsert`. "Add Multiple Models..." scans a base URL + API key through `models.remote_list`, lists what the endpoint serves, lets each display name be edited before confirming, and refuses alias collisions (skip or rename, never overwrite silently). |

### Skills Hub latency

An empty Skills or Experts tab is usually a latency problem, not a rendering bug: a cold `skills.swarmskillshub.recommend` measured 7.1 s (10 items) and 0.03 s from the catalog cache on this host through the corporate proxy, while the previous client used one opaque 60 s httpx timeout — so a stalled phase outlived the frontend budget and the list rendered empty. `30ed09d14` gives the Hub client per-phase budgets (connect 5 s, read 15 s, write 10 s, pool 5 s, capped by the existing total) and raises the recommend timeout to 45 s, so a stall fails fast and the caller falls back to the catalog cache.

### Verifying a packaged build

Never trust the version string as proof that an installer contains a change. After a build, grep the frozen bundle for a string unique to the change (a frontend test id, a retry message), confirm the printed SHA-256 independently, and let the bundled verifier scripts (`scripts\verify_*_bundle.py`) run before reporting the artifact as good.

### Workshop materials

`workshop/` holds the Dec 14 hands-on session deliverables (untracked, intentionally local): `JiuwenSwarm-Workshop-Facilitator-Handout-r9.docx`, `JiuwenSwarm-Workshop-Participant-Lab-Sheet-r9.docx`, `packages/` with the OneBox-ready expert / skill / team / reference-app ZIPs, and the `apps/workshop-guide/` companion app (9 segments, setup tab carries the pre-flight and Lab A assets). Workshop facts that the documents depend on: the installer is served from OneBox (`WorkSwarm-0.2.10-windows.exe`) in the current deck while the setup guide md points at GitHub Releases — keep whichever one the slide shows; UI starts in Chinese and is switched to English; models are added through Settings → Models → Add Model (Custom / OpenAI / 256K); Ascend endpoints are `http` not `https` and `free` vs `default` quota groups differ; connection failures are usually the corporate proxy (`NO_PROXY` in `%USERPROFILE%\.jiuwenswarm\config\.env`); and Linux attendees use only `/usr/local/bin/codeAgent` — WorkSwarm is never mentioned on the Linux track.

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
