<#
.SYNOPSIS
    Stop JiuwenSwarm local-source services — ONLY our custom ports.
.DESCRIPTION
    Kills processes listening on our custom ports (6173, 28092, 29000,
    29001, 19527) ONLY. Does NOT use command-line pattern matching, so
    it will never harm the default JiuwenSwarm installation running on
    ports 5173, 18092, 19000, 19001, 9527.
#>

$ErrorActionPreference = "SilentlyContinue"

# Our custom ports ONLY — never touch default ports (5173, 18092, 19000, 19001, 9527)
$customPorts = @(6173, 28092, 29000, 29001, 19527)

Write-Host "Stopping JiuwenSwarm local-source services (custom ports only)..." -ForegroundColor Cyan
Write-Host "  Custom ports: $($customPorts -join ', ')" -ForegroundColor DarkGray
Write-Host "  Default ports (untouched): 5173, 18092, 19000, 19001, 9527" -ForegroundColor DarkGray

# --- Kill anything listening on our custom ports ---
$netStat = netstat -ano 2>$null

foreach ($port in $customPorts) {
    $matches = $netStat | Select-String ":$port\s.*LISTENING"
    foreach ($line in $matches) {
        $parts = $line -split '\s+'
        $procId = $parts[-1].Trim()
        if ($procId -match '^\d+$' -and $procId -ne '0' -and $procId -ne "$PID") {
            Write-Host "  Killing PID $procId (port $port)" -ForegroundColor Yellow
            # Kill process tree (children first)
            taskkill /PID $procId /T /F 2>$null
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        }
    }
}

# --- Wait and verify ---
Start-Sleep -Seconds 2

$stillUp = @()
foreach ($port in $customPorts) {
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $tcp.Connect('127.0.0.1', $port)
        if ($tcp.Connected) { $stillUp += $port }
        $tcp.Close()
    } catch { }
}

if ($stillUp.Count -gt 0) {
    Write-Host "  WARNING: Ports still in use: $($stillUp -join ', ')" -ForegroundColor Red
} else {
    Write-Host "  All custom ports cleared." -ForegroundColor Green
}

Write-Host "Done." -ForegroundColor Green
