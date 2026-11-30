# Prepara el entorno de JobHunter (idempotente: se puede ejecutar varias veces).
# Uso: .\scripts\setup.ps1
# Nota: los comandos se lanzan con "python -m" porque Smart App Control bloquea los
# lanzadores .exe que genera uv (jobhunter.exe, alembic.exe, playwright.exe...).

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

function Invoke-Step([string]$Title, [scriptblock]$Block) {
    Write-Host "==> $Title" -ForegroundColor Cyan
    & $Block
    if ($LASTEXITCODE -ne 0) { throw "Fallo en: $Title (codigo $LASTEXITCODE)" }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv no esta instalado. Instalalo: https://docs.astral.sh/uv/getting-started/installation/"
}

# Python 3.12 oficial (firmado). pyproject.toml fija python-preference = only-system.
uv python find 3.12 *> $null
if ($LASTEXITCODE -ne 0) {
    throw "Falta Python 3.12 oficial. Instalalo con: winget install --id Python.Python.3.12 -e --scope user"
}

Invoke-Step 'Instalando dependencias (uv sync)' { uv sync }
Invoke-Step 'Instalando Chromium para Playwright' { uv run python -m playwright install chromium }

foreach ($name in 'app.yaml', 'profile.yaml', 'companies.yaml', 'voice.md') {
    $target = Join-Path 'config' $name
    $example = Join-Path 'config' ($name -replace '^([^.]+)\.', '$1.example.')
    if (-not (Test-Path $target) -and (Test-Path $example)) {
        Copy-Item $example $target
        Write-Host "    creado $target a partir de $example (rellenalo)" -ForegroundColor Yellow
    }
}

Invoke-Step 'Aplicando migraciones de la BD' { uv run python -m jobhunter db upgrade }

Write-Host "==> Comprobando el entorno (doctor)" -ForegroundColor Cyan
uv run python -m jobhunter doctor
