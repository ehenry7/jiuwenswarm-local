# Makefile for JiuwenSwarm
# Convenience targets wrapping uv / pytest / lint / build workflows.
# Run `make help` to list available targets.

# Default shell: fail fast on the first error, propagate exit codes.
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

# Run all Python invocations through `uv run` so the project venv is used.
# The Windows block below may override PY/UV with absolute paths; it must
# come after these defaults because the last assignment wins.
PY := uv run python
UV := uv

# Windows: /bin/bash does not resolve for native make, which then falls back
# to cmd.exe where printf/test do not exist (every recipe fails with
# "'printf' is not recognized"). Switch to Git Bash when it is installed at
# the standard location. Do NOT use plain `bash` from PATH: it is usually the
# WSL stub, which would run recipes inside WSL where uv/node do not exist.
# Detection uses wildcards instead of shell probes so it works under any
# parse-time shell; the long-path fallback needs a POSIX test, so it only
# helps once a bash exists. The short PROGRA~1/2 paths keep values free of
# spaces for older make builds. Set MAKE_SHELL to force a different shell.
# mingw-style make additionally executes "simple" recipe lines via
# CreateProcess without the shell, and CreateProcess cannot resolve
# PATH-only names, so `uv` is resolved to an absolute path (`where`, else
# the venv copy installed by `uv sync`) before any recipe runs.
ifeq ($(OS),Windows_NT)
GIT_BASH := $(firstword $(wildcard C:/PROGRA~1/Git/bin/bash.exe C:/PROGRA~2/Git/bin/bash.exe))
ifeq ($(GIT_BASH),)
GIT_BASH := $(firstword $(shell test -f "C:/Program Files/Git/bin/bash.exe" && echo "C:/Program Files/Git/bin/bash.exe"))
endif
ifneq (,$(GIT_BASH))
SHELL := $(GIT_BASH)
endif
ifdef MAKE_SHELL
SHELL := $(MAKE_SHELL)
endif
UV_RESOLVED := $(firstword $(shell where uv 2>/dev/null))
ifeq ($(UV_RESOLVED),)
ifneq (,$(wildcard $(CURDIR)/.venv/Scripts/uv.exe))
UV_RESOLVED := $(CURDIR)/.venv/Scripts/uv.exe
endif
endif
ifneq (,$(UV_RESOLVED))
UV := $(subst \,/,$(UV_RESOLVED))
PY := $(UV) run python
endif
endif

# Forward stop options, e.g. make restart-debug STOP_ARGS="--legacy-worker-pid 12345".
STOP_ARGS ?=

# Color output when stdout is a tty.
ifneq (, $(shell test -t 1 && echo 1))
	C_RESET := \033[0m
	C_INFO  := \033[1;34m
	C_OK    := \033[1;32m
	C_WARN  := \033[1;33m
else
	C_RESET :=
	C_INFO  :=
	C_OK    :=
	C_WARN  :=
endif

# Target that is not a file -> always considered out of date.
.PHONY: help install sync lock update-deps update-openjiuwen test test-unit test-integration \
		test-cov lint lint-fix format typecheck clean build exe \
		init start start-debug start-debug-rebuild restart-debug restart-debug-fast stop \
		genai-semconv check-genai-semconv openjiuwen-semconv check-openjiuwen-semconv

# The generator updates this repository's TypeScript constants and the sibling
# agent-core checkout's Python constants in one pass. Override either variable
# when the repositories are checked out in a different layout or when bumping
# the pinned upstream revision.
AGENT_CORE_DIR ?= ../agent-core
GENAI_SEMCONV_REVISION ?=

# ----------------------------------------------------------------------
# Setup
# ----------------------------------------------------------------------

# GnuWin32-style make executes recipe lines that carry no shell metacharacter
# directly via CreateProcess, bypassing $(SHELL); the awk line below would then
# fail because `awk` (and its single-quoted program) only exist inside the
# shell. The trailing `| cat` pipe forces the line through $(SHELL) so awk runs
# with its usual quoting there; on Linux/Git make it is a harmless no-op.
help: ## Show this help
	@printf "$(C_INFO)JiuwenSwarm Makefile targets:$(C_RESET)\n\n"
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / { printf "  $(C_OK)%-20s$(C_RESET) %s\n", $$1, $$2 }' $(MAKEFILE_LIST) | cat
	@printf "\n"

install: sync ## Install the project (editable) into the uv venv
	$(UV) pip install -e .

sync: ## Sync the environment from uv.lock (no upgrades)
	$(UV) sync

lock: ## Re-resolve uv.lock from pyproject.toml (all packages)
	$(UV) lock

update-deps: ## Upgrade all locked dependencies to their latest allowed version
	$(UV) lock --upgrade
	$(UV) sync

# ----------------------------------------------------------------------
# Update the official Core revision in pyproject.toml before re-locking.
# Gateway declares a compatible version range, not a competing Git revision.
# ----------------------------------------------------------------------

update-openjiuwen: ## Re-lock after updating the official openjiuwen revision
	@printf "$(C_INFO)Resolving the configured openjiuwen revision...$(C_RESET)\n"
	$(UV) lock --upgrade-package openjiuwen
	$(UV) sync
	@printf "$(C_OK)openjiuwen resolved revision:$(C_RESET)\n"
	@awk '/^name = "openjiuwen"/{f=1} f && /^source = /{sub(/.*#/,""); sub(/".*/,""); print "  commit " $$0; f=0}' uv.lock

# ----------------------------------------------------------------------
# OpenTelemetry GenAI semantic conventions
# ----------------------------------------------------------------------

genai-semconv: ## Regenerate Python and TypeScript GenAI semantic constants
	$(PY) scripts/genai_semconv/generate.py \
		--agent-core-dir "$(AGENT_CORE_DIR)" \
		--revision "$(GENAI_SEMCONV_REVISION)"

check-genai-semconv: ## Check generated GenAI constants without modifying files
	$(PY) scripts/genai_semconv/generate.py \
		--agent-core-dir "$(AGENT_CORE_DIR)" \
		--revision "$(GENAI_SEMCONV_REVISION)" \
		--check

openjiuwen-semconv: ## Regenerate TypeScript OpenJiuwen trajectory constants from agent-core
	$(PY) scripts/genai_semconv/generate_openjiuwen.py \
		--agent-core-dir "$(AGENT_CORE_DIR)"

check-openjiuwen-semconv: ## Check generated OpenJiuwen trajectory constants without modifying files
	$(PY) scripts/genai_semconv/generate_openjiuwen.py \
		--agent-core-dir "$(AGENT_CORE_DIR)" \
		--check

# ----------------------------------------------------------------------
# Run — workspace init & launching services
# ----------------------------------------------------------------------

init: ## Initialize the jiuwenswarm workspace (~/.jiuwenswarm)
	@printf "$(C_INFO)Initializing jiuwenswarm workspace...$(C_RESET)\n"
	$(UV) run jiuwenswarm-init

start-debug: ## Start services in debug mode, reusing the existing frontend build
	@printf "$(C_INFO)Starting services in debug mode (skip build)...$(C_RESET)\n"
	$(UV) run jiuwenswarm-start debug --skip-build

start: start-debug ## Alias for start-debug (services start without a frontend rebuild)

start-debug-rebuild: ## Start services in debug mode, rebuilding the frontend first
	@printf "$(C_INFO)Starting services in debug mode (full build)...$(C_RESET)\n"
	$(UV) run jiuwenswarm-start debug

restart-debug: ## Stop the debug service, then start it again with a frontend rebuild
	@printf "$(C_INFO)Restarting debug service (stop + full build)...$(C_RESET)\n"
	$(UV) run jiuwenswarm-stop $(STOP_ARGS)
	$(UV) run jiuwenswarm-start debug

restart-debug-fast: ## Stop the debug service, then start it again reusing the existing frontend build
	@printf "$(C_INFO)Restarting debug service (stop + skip build)...$(C_RESET)\n"
	$(UV) run jiuwenswarm-stop $(STOP_ARGS)
	$(UV) run jiuwenswarm-start debug --skip-build

stop: ## Stop the background debug service started by start-debug
	@printf "$(C_INFO)Stopping debug service...$(C_RESET)\n"
	$(UV) run jiuwenswarm-stop $(STOP_ARGS)

# ----------------------------------------------------------------------
# Testing — wraps the run_tests.sh helper for richer flags
# ----------------------------------------------------------------------

test: ## Run the full test suite
	@$(SHELL) run_tests.sh

test-unit: ## Run only unit tests
	@$(SHELL) run_tests.sh -u

test-integration: ## Run only integration tests
	@$(SHELL) run_tests.sh -i

test-cov: ## Run tests and emit an HTML coverage report
	@$(SHELL) run_tests.sh -c

# ----------------------------------------------------------------------
# Lint & format
# ----------------------------------------------------------------------

lint: ## Run ruff + pylint + mypy + codespell (read-only)
	$(PY) -m ruff check .
	$(PY) -m pylint jiuwenswarm || true
	$(PY) -m mypy jiuwenswarm || true
	$(PY) -m codespell || true

lint-fix: ## Apply ruff's auto-fixes
	$(PY) -m ruff check --fix .

format: ## Format code with ruff
	$(PY) -m ruff format .

typecheck: ## Run mypy only
	$(PY) -m mypy jiuwenswarm

# ----------------------------------------------------------------------
# Build & clean
# ----------------------------------------------------------------------

build: ## Build the wheel/sdist via the project build script
	@$(SHELL) scripts/build.sh

# ----------------------------------------------------------------------
# Windows executable packaging
# ----------------------------------------------------------------------

# Build the Windows executable + Inno Setup installer from sources through
# the official wrapper scripts/build-exe.ps1: uv sync -> frontend build ->
# PyInstaller (scripts/jiuwenswarm.spec) -> frozen-bundle verification ->
# installer. Output: dist/<dist dir>/ (frozen app, e.g. dist/workswarm/)
# and dist/<setup file> (installer exe, e.g. WorkSwarm-<version>-windows.exe).
# Signing is skipped by default for local builds; pass EXE_SIGN=1 to require
# a code-signing certificate (release builds, needs signtool + certificate).
ifeq ($(EXE_SIGN),1)
EXE_NOSIGN := 0
EXE_REQUIRE_SIGNING := 1
else
EXE_NOSIGN := 1
EXE_REQUIRE_SIGNING := 0
endif

exe: ## Build the Windows exe + installer from sources (scripts/build-exe.ps1)
ifeq ($(OS),Windows_NT)
	@printf "$(C_INFO)Building the Windows executable + installer (this can take a while)...$(C_RESET)\n" \
		&& NOSIGN=$(EXE_NOSIGN) REQUIRE_SIGNING=$(EXE_REQUIRE_SIGNING) \
		powershell.exe -NoProfile -ExecutionPolicy Bypass -File ./scripts/build-exe.ps1
else
	@printf "$(C_WARN)'make exe' builds the Windows executable only; use scripts/build-macos.sh on macOS or 'make build' for wheels.$(C_RESET)\n" && exit 1
endif

clean: ## Remove build artifacts, caches, and coverage output
	rm -rf build/ dist/ .eggs/ *.egg-info htmlcov/ .pytest_cache/ .mypy_cache/ .ruff_cache/
	find . -type d -name '__pycache__' -prune -exec rm -rf {} +
