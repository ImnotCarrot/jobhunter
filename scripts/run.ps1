# Arranca la app web de JobHunter en http://127.0.0.1:8000 (solo local).
# Uso: .\scripts\run.ps1 [-Port 8000]
param([int]$Port = 8000)

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

if (-not (Test-Path 'src/jobhunter/web/app.py')) {
    Write-Host 'La interfaz web todavia no existe (llega en la Fase 7).' -ForegroundColor Yellow
    Write-Host 'Mientras tanto usa la CLI:  .\scripts\jh.ps1 --help'
    exit 1
}

uv run python -m uvicorn jobhunter.web.app:app --host 127.0.0.1 --port $Port
exit $LASTEXITCODE
