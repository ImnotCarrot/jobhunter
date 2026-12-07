# Lo ejecuta la tarea programada (ver schedule.ps1): `jobs search` (correo, recolectar, analizar y
# puntuar, como «Buscar ahora») y salida a data/logs/schedule.log.
# Sin procesos residentes: se ejecuta, escribe el log y termina.
$ErrorActionPreference = 'Continue'
$root = Join-Path $PSScriptRoot '..'
Set-Location $root
$logDir = Join-Path $root 'data\logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir 'schedule.log'
$env:PYTHONIOENCODING = 'utf-8'
$env:COLUMNS = '120'

"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') jobs search =====" | Out-File -Append -Encoding utf8 $log
uv run python -m jobhunter jobs search *>&1 | Out-File -Append -Encoding utf8 $log
$code = $LASTEXITCODE
"exit $code" | Out-File -Append -Encoding utf8 $log

# Mantener el log acotado (últimas ~5000 líneas).
$lines = Get-Content $log -Encoding utf8
if ($lines.Count -gt 6000) { $lines | Select-Object -Last 5000 | Set-Content -Encoding utf8 $log }
exit $code
