<#
.SYNOPSIS
    Restart the local-source JiuwenSwarm stack in one shot.

.DESCRIPTION
    Stops everything holding the custom ports (28092, 29000, 29001, 6173,
    19527), falls back to scripts\force-stop.ps1 when something survives,
    starts the stack again and waits until the ports answer.

    Session history lives on disk under
    .jiuwenswarm-data\agent\sessions\<id>\ and is never touched, so sessions
    can be reopened from the sidebar afterwards. An in-flight agent turn is
    killed mid-stream, because stop.ps1 uses taskkill /T /F and has no
    graceful shutdown.

    Run this from a terminal OUTSIDE the app. A session that invokes it
    kills its own host process and dies mid-script.

.PARAMETER TimeoutSeconds
    How long to wait for 28092/29000/29001 to come back. Default 120.

.PARAMETER SkipStart
    Stop only, do not restart.

.PARAMETER NoBrowser
    Start the stack via -Background so no Chrome window is opened.

.EXAMPLE
    pwsh -File scripts\restart.ps1

.EXAMPLE
    pwsh -File scripts\restart.ps1 -SkipStart
#>
[CmdletBinding()]
param(
    [ValidateRange(10, 900)]
    [int]$TimeoutSeconds = 120,
    [switch]$SkipStart,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'

$Ports = @(28092, 29000, 29001, 6173, 19527)
$Required = @(28092, 29000, 29001)
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ScriptsDir = Join-Path $RepoRoot 'scripts'

function Test-Port {
    param([int]$Port)
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $task = $client.ConnectAsync('127.0.0.1', $Port)
        if (-not $task.Wait(400)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Get-OpenPorts {
    $result = @()
    foreach ($port in $Ports) {
        if (Test-Port -Port $port) { $result += $port }
    }
    return $result
}

function Get-SwarmProcesses {
    return @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'jiuwenswarm' })
}

Write-Host ""
Write-Host "=== JiuwenSwarm restart ===" -ForegroundColor Cyan
Write-Host "repo: $RepoRoot" -ForegroundColor DarkGray

# --- 1. stop ---------------------------------------------------------------
Write-Host ""
Write-Host "[1/4] stopping" -ForegroundColor Cyan
& pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ScriptsDir 'stop.ps1')
Start-Sleep -Seconds 2

$open = Get-OpenPorts
$procs = Get-SwarmProcesses
if ($open.Count -gt 0 -or $procs.Count -gt 0) {
    Write-Host "  residue found (ports: $(if ($open) { $open -join ',' } else { 'none' }); processes: $($procs.Count)) - escalating to force-stop" -ForegroundColor Yellow
    & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ScriptsDir 'force-stop.ps1')
    Start-Sleep -Seconds 3
    $open = Get-OpenPorts
    $procs = Get-SwarmProcesses
}

if ($open.Count -gt 0 -or $procs.Count -gt 0) {
    Write-Host ""
    Write-Host "FAILED: stack is still running (ports: $($open -join ','); processes: $($procs.Count))" -ForegroundColor Red
    exit 1
}
Write-Host "  custom ports free, no jiuwenswarm process left" -ForegroundColor Green

if ($SkipStart) {
    Write-Host ""
    Write-Host "[2/4] -SkipStart set, stopping here" -ForegroundColor Yellow
    exit 0
}

# --- 2. start --------------------------------------------------------------
Write-Host ""
Write-Host "[2/4] starting" -ForegroundColor Cyan
$startArgs = @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass',
    '-File', (Join-Path $ScriptsDir 'start-backend-frontend.ps1')
)
if ($NoBrowser) { $startArgs += '-Background' }
Start-Process -FilePath 'pwsh' -ArgumentList $startArgs -WorkingDirectory $RepoRoot -WindowStyle Minimized | Out-Null

# --- 3. wait ---------------------------------------------------------------
Write-Host ""
Write-Host "[3/4] waiting for ports (timeout ${TimeoutSeconds}s)" -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$missing = $Required
do {
    Start-Sleep -Seconds 2
    $open = Get-OpenPorts
    $missing = @()
    foreach ($port in $Required) {
        if ($open -notcontains $port) { $missing += $port }
    }
    $upLabel = if ($open.Count -gt 0) { $open -join ',' } else { '-' }
    $waitLabel = if ($missing.Count -gt 0) { " waiting: $($missing -join ',')" } else { '' }
    Write-Host "  up: $upLabel$waitLabel" -ForegroundColor DarkGray
} while ($missing.Count -gt 0 -and (Get-Date) -lt $deadline)

# --- 4. report -------------------------------------------------------------
Write-Host ""
Write-Host "[4/4] status" -ForegroundColor Cyan
$rows = foreach ($port in $Ports) {
    [pscustomobject]@{ Port = $port; Listening = (Test-Port -Port $port) }
}
$rows | Format-Table -AutoSize | Out-String | Write-Host

if ($missing.Count -gt 0) {
    Write-Host "INCOMPLETE: not listening: $($missing -join ', ')" -ForegroundColor Red
    Write-Host "  check .jiuwenswarm-data\agent\.logs\ (agent_server.log, gateway.log, ws-dev.log)" -ForegroundColor DarkGray
    exit 1
}

Write-Host "OK: 28092 / 29000 / 29001 are up." -ForegroundColor Green
Write-Host "Sessions were not touched - reopen them from the sidebar." -ForegroundColor Green
exit 0
