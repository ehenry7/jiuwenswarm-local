<#
.SYNOPSIS
    Start JiuwenSwarm with custom ports and isolated data directory.
.DESCRIPTION
    Launches the backend + frontend from local source code using custom port
    assignments and a separate data directory, so it does NOT collide with any
    existing default JiuwenSwarm/WorkSwarm installation (~/.jiuwenswarm).
.EXAMPLE
    .\start-custom.ps1
    .\start-custom.ps1 debug
#>

$ErrorActionPreference = "Stop"

# --- Paths (resolved from this script's own location — no hard-coded folders) ---
$ScriptsDir = $PSScriptRoot
$RepoRoot   = Split-Path -Parent $ScriptsDir
$DataDir    = Join-Path $RepoRoot '.jiuwenswarm-data'

# --- Data directory isolation ---
# Redirect ALL workspace data to a separate directory (NOT ~/.jiuwenswarm)
$env:JIUWENSWARM_DATA_DIR = $DataDir

# --- Custom ports — all offset from defaults to avoid conflicts ---
$env:JIUWENSWARM_AGENT_SERVER_PORT = "28092"
$env:JIUWENSWARM_WEB_PORT = "29000"
$env:JIUWENSWARM_GATEWAY_PORT = "29001"
$env:JIUWENSWARM_FRONTEND_PORT = "6173"
$env:LOCAL_OPENAI_PROXY_PORT = "19527"

Write-Host "Starting JiuwenSwarm (local source, isolated)" -ForegroundColor Cyan
Write-Host "  Data dir:       $DataDir" -ForegroundColor Yellow
Write-Host "  Frontend:       http://localhost:6173" -ForegroundColor Green
Write-Host "  Web (WS/API):   ws://localhost:29000" -ForegroundColor Green
Write-Host "  Agent Server:   http://localhost:28092" -ForegroundColor Green
Write-Host "  Gateway:        http://localhost:29001" -ForegroundColor Green
Write-Host "  OpenAI Proxy:   http://localhost:19527" -ForegroundColor Green
Write-Host ""

Set-Location $RepoRoot
jiuwenswarm-start $args
