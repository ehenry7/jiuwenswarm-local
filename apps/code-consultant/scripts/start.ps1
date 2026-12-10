$ErrorActionPreference = "Stop"
$appServer = Join-Path $PSScriptRoot "app_server.py"
if (-not (Test-Path -LiteralPath $appServer -PathType Leaf)) { $appServer = $env:WORKSWARM_STATIC_SERVER }
$info = New-Object System.Diagnostics.ProcessStartInfo
$info.FileName = $env:WORKSWARM_PYTHON
$info.Arguments = '"' + $appServer + '"'
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$server = [System.Diagnostics.Process]::Start($info)
$server.WaitForExit()
exit $server.ExitCode
