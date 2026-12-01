# Lo ejecuta la tarea programada de scripts\digest.ps1: abre la app en la bandeja con --digest.
$ErrorActionPreference = 'Continue'
$root = Join-Path $PSScriptRoot '..'
Set-Location $root
$logDir = Join-Path $root 'data\logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir 'schedule.log'
$env:PYTHONIOENCODING = 'utf-8'
"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ui --digest =====" | Out-File -Append -Encoding utf8 $log
uv run python -m jobhunter.ui --digest *>&1 | Out-File -Append -Encoding utf8 $log
exit $LASTEXITCODE
