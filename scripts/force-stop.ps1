$ports = @(6173, 28092, 29000, 29001, 19527)
foreach ($p in $ports) {
    $lines = netstat -ano | Select-String ":$p\s.*LISTENING"
    if ($lines) {
        foreach ($l in $lines) {
            $pidStr = ($l -split '\s+')[-1].Trim()
            if ($pidStr -match '^\d+$') {
                Write-Host "Port $p held by PID $pidStr - killing" -ForegroundColor Red
                Stop-Process -Id $pidStr -Force -ErrorAction SilentlyContinue
            }
        }
    } else {
        Write-Host "Port $p clear" -ForegroundColor Green
    }
}

# Also kill any python processes running jiuwenswarm
Write-Host "`nKilling jiuwenswarm python processes..." -ForegroundColor Cyan
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'jiuwenswarm' }
foreach ($proc in $procs) {
    Write-Host "  Killing PID $($proc.ProcessId): $($proc.Name)" -ForegroundColor Yellow
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
}

# Kill any node processes serving Vite
Write-Host "Killing Vite/node processes..." -ForegroundColor Cyan
$nodeProcs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'vite|npm.*run.*dev' }
foreach ($proc in $nodeProcs) {
    Write-Host "  Killing PID $($proc.ProcessId): $($proc.Name)" -ForegroundColor Yellow
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
}

Start-Sleep 3
Write-Host "`nFinal port check:" -ForegroundColor Cyan
foreach ($p in $ports) {
    $lines = netstat -ano | Select-String ":$p\s.*LISTENING"
    if ($lines) {
        Write-Host "  Port $p STILL HELD" -ForegroundColor Red
    } else {
        Write-Host "  Port $p clear" -ForegroundColor Green
    }
}
