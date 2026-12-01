# Abre la aplicación de escritorio de JobHunter (Qt, Windows 11).
# Uso: .\scripts\run.ps1
# Smart App Control bloquea los .exe que genera uv: se lanza siempre con `python -m`.

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

if (-not (Test-Path 'src/jobhunter/ui/app.py')) {
    Write-Host 'No se encuentra la interfaz de escritorio (src/jobhunter/ui).' -ForegroundColor Yellow
    Write-Host 'Mientras tanto usa la CLI:  .\scripts\jh.ps1 --help'
    exit 1
}

uv run python -m jobhunter.ui
exit $LASTEXITCODE
