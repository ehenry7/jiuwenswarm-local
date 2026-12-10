$ErrorActionPreference = "Stop"

# 读取实例上下文
$contextPath = $env:WORKSWARM_INSTANCE_CONTEXT

# 停止应用进程
$port = $env:WORKSWARM_APP_PORT
if (-not $port) { $port = $env:PORT }

if ($port) {
    $connections = Get-NetTCPConnection -LocalPort $port -ErrorAction SilentlyContinue
    foreach ($conn in $connections) {
        Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
    }
}

# 清理临时资源
if ($contextPath -and (Test-Path "$contextPath\tmp")) {
    Remove-Item -Path "$contextPath\tmp\*" -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "应用已停止"
