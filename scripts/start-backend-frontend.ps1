<#
.SYNOPSIS
    Start JiuwenSwarm backend + frontend from local source with custom ports
    and isolated data directory.
.DESCRIPTION
    Starts two processes:
      1. Backend:  python -m jiuwenswarm.app --keep-worker  (agent server + gateway)
      2. Frontend: npm run dev  (Vite dev server with hot reload)
    Both use custom ports and a separate data directory so they don't collide
    with any existing default JiuwenSwarm installation.
.PARAMETER Mode
    'dev'  = backend (agent server) + Vite dev server (default, hot reload)
    'all'  = backend (agent server + web channel) — no Vite, uses built dist
    'app'  = backend only (agent server)
    'web'  = web channel only (WebSocket server)
.PARAMETER Background
    Accepted for compatibility; services always run detached with their logs in
    <repo>\scripts\logs\ (they are never attached to this window's console).
.EXAMPLE
    .\start-backend-frontend.ps1
    .\start-backend-frontend.ps1 -Mode dev
    .\start-backend-frontend.ps1 -Background
#>

param(
    [ValidateSet('dev','all','app','web')]
    [string]$Mode = 'dev',
    [switch]$Background
)

$ErrorActionPreference = "Stop"

# --- Paths (resolved from this script's own location — no hard-coded folders) ---
# $ScriptsDir is <repo>\scripts, so the repo root is its parent. Logs and the
# isolated data dir live inside the repo, so a clone works wherever it sits.
$ScriptsDir    = $PSScriptRoot
$RepoRoot      = Split-Path -Parent $ScriptsDir
$JiuwenSrc     = $RepoRoot
$FrontendDir   = Join-Path $RepoRoot 'jiuwenswarm\channels\web\frontend'
$LogDir        = Join-Path $ScriptsDir 'logs'
$DataDir       = Join-Path $RepoRoot '.jiuwenswarm-data'

# --- Python interpreter (prefer the repo's .venv created by 'uv sync') ---
$PythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $PythonExe)) { $PythonExe = 'python' }

# --- Create log dir ---
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# Empty file used as stdin for the service processes (see Start-JiuwenProcess).
$StdinNull = "$LogDir\stdin_null.txt"
if (-not (Test-Path $StdinNull)) {
    New-Item -ItemType File -Force -Path $StdinNull | Out-Null
}

# --- Timestamp for log files ---
$ts = Get-Date -Format "yyyyMMdd_HHmmss"

# --- Environment variables for all child processes ---
$envVars = @{
    'JIUWENSWARM_DATA_DIR'              = $DataDir
    'JIUWENSWARM_AGENT_SERVER_PORT'     = '28092'
    'JIUWENSWARM_WEB_PORT'              = '29000'
    'JIUWENSWARM_GATEWAY_PORT'          = '29001'
    'JIUWENSWARM_FRONTEND_PORT'         = '6173'
    'LOCAL_OPENAI_PROXY_PORT'           = '19527'
    'AGENT_SERVER_PORT'                 = '28092'
    'AGENT_PORT'                        = '28092'
    'WEB_PORT'                          = '29000'
    'GATEWAY_PORT'                      = '29001'
    'FRONTEND_PORT'                     = '6173'
    # Redirect the runtime worker IPC pipe into the isolated data dir so it
    # does not collide with (or inherit permissions from) the default
    # installation's ~/.jiuwenswarm/run/runtime-worker.pipe.
    'JIUWENSWARM_RUNTIME_SOCKET'        = "$DataDir\run\runtime-worker.pipe"
}

# Apply env vars to current process so child processes inherit them
foreach ($key in $envVars.Keys) {
    Set-Item -Path "Env:$key" -Value $envVars[$key]
}

# --- Bypass the system proxy for the local service probes ---
# Corporate environments export HTTP_PROXY/HTTPS_PROXY; PowerShell 7 honors
# them and would route the "Waiting for services" checks (localhost:6173 /
# 127.0.0.1:29000) through the remote proxy, which cannot reach this
# machine's own loopback - every probe then fails with a false
# "not responding" even though all services are up. NO_PROXY is the one
# switch both pwsh 7 (env-var proxy support) and most child tools agree on.
# Append to an existing list instead of overwriting it, and set both
# spellings so POSIX-spelled children (curl, git, ...) pick it up too.
$noProxyHosts = @('localhost', '127.0.0.1', '::1')
$existingNoProxy = @($env:NO_PROXY -split ',') + @($env:no_proxy -split ',') |
    Where-Object { $_ -and $_.Trim() } |
    ForEach-Object { $_.Trim() } |
    Select-Object -Unique
$mergedNoProxy = (($existingNoProxy + $noProxyHosts) | Select-Object -Unique) -join ','
$env:NO_PROXY  = $mergedNoProxy
$env:no_proxy  = $mergedNoProxy

# --- Helper: start a process ---
function Start-JiuwenProcess {
    param(
        [string]$Name,
        [string[]]$Command,
        [string]$WorkingDir,
        [string]$LogFile
    )
    Write-Host "  Starting $Name..." -ForegroundColor White
    Write-Host "    cmd:  $($Command -join ' ')" -ForegroundColor DarkGray
    Write-Host "    cwd:  $WorkingDir" -ForegroundColor DarkGray
    Write-Host "    log:  $LogFile" -ForegroundColor DarkGray

    # The services must NOT share this shell's console. With -NoNewWindow the
    # child attaches to the caller's console and keeps the console input mode
    # it sets (e.g. cmd.exe -> npm run dev leaves PROCESSED/LINE cleared), which
    # breaks the prompt after the script exits: Backspace echoes ^H, Tab and
    # arrow keys stop working, Ctrl-C no longer interrupts. Launching without
    # -NoNewWindow gives each child its own console, and redirecting stdin keeps
    # it from reading (and stealing) keys typed in this window. -WindowStyle
    # Hidden keeps that private console invisible, so no extra terminal windows
    # pop up. Output was already redirected to log files, so nothing is lost.
    $proc = Start-Process -FilePath $Command[0] `
        -ArgumentList $Command[1..($Command.Length-1)] `
        -WorkingDirectory $WorkingDir `
        -RedirectStandardOutput $LogFile `
        -RedirectStandardError "$LogFile.err" `
        -RedirectStandardInput $StdinNull `
        -WindowStyle Hidden `
        -PassThru
    return $proc
}

# --- Print header ---
Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  JiuwenSwarm — Local Source Startup" -ForegroundColor Cyan
Write-Host "  Mode: $Mode" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Data dir:    $DataDir" -ForegroundColor Yellow
Write-Host "  Frontend:    http://localhost:6173" -ForegroundColor Green
Write-Host "  Web (WS):    ws://localhost:29000" -ForegroundColor Green
Write-Host "  Agent Srv:   http://localhost:28092" -ForegroundColor Green
Write-Host "  Gateway:     http://localhost:29001" -ForegroundColor Green
Write-Host "  OpenAI Proxy:http://localhost:19527" -ForegroundColor Green
Write-Host "  Logs:        $LogDir" -ForegroundColor DarkGray
Write-Host ""

$processes = @()

# --- Start backend (agent server) ---
if ($Mode -in @('dev','all','app')) {
    $backendLog = "$LogDir\backend_$ts.log"
    $backendCmd = @($PythonExe, '-m', 'jiuwenswarm.app')
    $proc = Start-JiuwenProcess -Name 'Backend (agent server)' -Command $backendCmd -WorkingDir $RepoRoot -LogFile $backendLog
    $processes += [PSCustomObject]@{ Name='Backend'; PID=$proc.Id; Log=$backendLog }
    Write-Host "  Backend PID: $($proc.Id)" -ForegroundColor Green
}

# --- Start web channel (for 'all' mode — WebSocket server, no Vite) ---
if ($Mode -eq 'all') {
    $webLog = "$LogDir\webchannel_$ts.log"
    $webCmd = @($PythonExe, '-m', 'jiuwenswarm.channels.web.app_web')
    $proc = Start-JiuwenProcess -Name 'Web Channel (WebSocket)' -Command $webCmd -WorkingDir $RepoRoot -LogFile $webLog
    $processes += [PSCustomObject]@{ Name='WebChannel'; PID=$proc.Id; Log=$webLog }
    Write-Host "  Web Channel PID: $($proc.Id)" -ForegroundColor Green
}

# --- Start frontend (Vite dev server for 'dev' mode) ---
if ($Mode -eq 'dev') {
    $frontendLog = "$LogDir\frontend_$ts.log"
    # npm run dev on Windows needs cmd /c wrapper
    $frontendCmd = @('cmd', '/c', 'npm', 'run', 'dev')
    $proc = Start-JiuwenProcess -Name 'Frontend (Vite dev)' -Command $frontendCmd -WorkingDir $FrontendDir -LogFile $frontendLog
    $processes += [PSCustomObject]@{ Name='Frontend'; PID=$proc.Id; Log=$frontendLog }
    Write-Host "  Frontend PID: $($proc.Id)" -ForegroundColor Green
}

# --- Start web channel only ---
if ($Mode -eq 'web') {
    $webLog = "$LogDir\webchannel_$ts.log"
    $webCmd = @($PythonExe, '-m', 'jiuwenswarm.channels.web.app_web')
    $proc = Start-JiuwenProcess -Name 'Web Channel (WebSocket)' -Command $webCmd -WorkingDir $RepoRoot -LogFile $webLog
    $processes += [PSCustomObject]@{ Name='WebChannel'; PID=$proc.Id; Log=$webLog }
    Write-Host "  Web Channel PID: $($proc.Id)" -ForegroundColor Green
}

# --- Save PIDs for stop script ---
$pidFile = "$LogDir\running_pids.json"
$processes | ConvertTo-Json | Set-Content -Path $pidFile

Write-Host ""
Write-Host "Services started. PIDs saved to $pidFile" -ForegroundColor Green
Write-Host ""
Write-Host "To view logs:" -ForegroundColor Yellow
foreach ($p in $processes) {
    Write-Host "  $($p.Name): tail -f $($p.Log)" -ForegroundColor DarkGray
}
Write-Host ""
Write-Host "To stop: powershell -File $ScriptsDir\stop.ps1" -ForegroundColor Yellow
Write-Host "Or kill PIDs: $($processes.PID -join ', ')" -ForegroundColor DarkGray

# --- Wait for services to come up ---
if (-not $Background) {
    Write-Host ""
    Write-Host "Waiting for services to start..." -ForegroundColor Cyan
    Start-Sleep -Seconds 5

    # Port 6173 (Vite frontend): HTTP 200 expected
    # Port 29000 (Web channel): any HTTP response means it's up (404 on / is normal)
    # Port 28092 (Agent server): WebSocket-only, TCP connect check
    # Belt and braces for the proxy bypass: -NoProxy exists only in PowerShell
    # 6+, so it is added only when running on pwsh; under Windows PowerShell
    # 5.1 the NO_PROXY env var set above plus the WinINET ProxyOverride
    # (127.0.0.1*, <local>) keep loopback requests off the corporate proxy.
    $httpProbeArgs = @{ UseBasicParsing = $true; TimeoutSec = 3 }
    if ($PSVersionTable.PSVersion.Major -ge 6) {
        $httpProbeArgs['NoProxy'] = $true
    }
    $checks = @(
        @{ Port = 6173;  Method = 'http';  Label = 'Frontend (Vite)' },
        @{ Port = 29000; Method = 'any';   Label = 'Web Channel' },
        @{ Port = 28092; Method = 'tcp';   Label = 'Agent Server (WS)' }
    )

    foreach ($check in $checks) {
        $port = $check.Port
        $method = $check.Method
        $label = $check.Label
        $tries = 0
        $maxTries = 15
        $ok = $false
        while ($tries -lt $maxTries) {
            if ($method -eq 'http') {
                try {
                    $r = Invoke-WebRequest -Uri "http://localhost:$port" @httpProbeArgs
                    Write-Host "  $label (port $port) : HTTP $($r.StatusCode) OK" -ForegroundColor Green
                    $ok = $true; break
                } catch { Start-Sleep -Seconds 2; $tries++ }
            } elseif ($method -eq 'any') {
                try {
                    # Any HTTP response (even 404/426) means the server is listening
                    $r = Invoke-WebRequest -Uri "http://localhost:$port/" @httpProbeArgs -ErrorAction Stop
                    Write-Host "  $label (port $port) : HTTP $($r.StatusCode) OK" -ForegroundColor Green
                    $ok = $true; break
                } catch {
                    # 404/426 are still "server is responding" — check the exception
                    $code = $_.Exception.Response.StatusCode.value__
                    if ($code -and $code -ge 200) {
                        Write-Host "  $label (port $port) : HTTP $code (listening) OK" -ForegroundColor Green
                        $ok = $true; break
                    }
                    Start-Sleep -Seconds 2; $tries++
                }
            } elseif ($method -eq 'tcp') {
                try {
                    $tcp = New-Object System.Net.Sockets.TcpClient
                    $tcp.Connect('127.0.0.1', $port)
                    if ($tcp.Connected) {
                        Write-Host "  $label (port $port) : TCP connected OK" -ForegroundColor Green
                        $tcp.Close(); $ok = $true; break
                    }
                } catch { Start-Sleep -Seconds 2; $tries++ }
            }
        }
        if (-not $ok) {
            Write-Host "  $label (port $port) : not responding (check logs in $LogDir)" -ForegroundColor Yellow
        }
    }

    # --- Launch Chrome in app mode ---
    $frontendUrl = "http://localhost:6173"

    # Find Chrome executable
    $chromePaths = @(
        "${env:ProgramFiles}\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "${env:LocalAppData}\Google\Chrome\Application\chrome.exe"
    )
    $chromeExe = $null
    foreach ($p in $chromePaths) {
        if (Test-Path $p) {
            $chromeExe = $p
            break
        }
    }

    if ($chromeExe) {
        Write-Host ""
        Write-Host "Launching Chrome (app mode)..." -ForegroundColor Cyan
        # --app=URL opens a borderless window without tabs/URL bar
        # --user-data-dir isolates this from the user's normal Chrome profile
        # --disable-extensions prevents browser extensions (React DevTools, ad
        #   blockers, translators) from injecting DOM nodes that cause React's
        #   reconciler to throw "insertBefore: node is not a child of this node"
        $appDir = Join-Path $ScriptsDir 'chrome-app-profile'
        Start-Process -FilePath $chromeExe -ArgumentList "--app=$frontendUrl", "--user-data-dir=$appDir", "--window-size=1400,900", "--disable-extensions"
        Write-Host "  Chrome opened: $frontendUrl (extensions disabled)" -ForegroundColor Green
    } else {
        Write-Host "  Chrome not found — open $frontendUrl manually" -ForegroundColor Yellow
    }
}
