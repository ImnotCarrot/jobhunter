<#
.SYNOPSIS
  Copia de seguridad de data/ (BD, CV maestro, facts, documentos) y config/ en un zip con fecha.
.EXAMPLE
  .\scripts\backup.ps1                       # -> backups\jobhunter-AAAAMMDD-HHMMSS.zip (ignorado por git)
  .\scripts\backup.ps1 -Destino D:\copias -Mantener 10
#>
param(
    [string]$Destino = (Join-Path (Split-Path $PSScriptRoot -Parent) "backups"),
    [int]$Mantener = 10
)
$ErrorActionPreference = "Stop"
$raiz = Split-Path $PSScriptRoot -Parent
New-Item -ItemType Directory -Force $Destino | Out-Null
$zip = Join-Path (Resolve-Path $Destino) ("jobhunter-{0:yyyyMMdd-HHmmss}.zip" -f (Get-Date))
# Excluye logs y caché de páginas; incluye data/, config/ y .env (contiene secretos: guarda el zip en sitio privado).
$items = @("data", "config", ".env") | ForEach-Object { Join-Path $raiz $_ } | Where-Object { Test-Path $_ }
$tmp = Join-Path $env:TEMP ("jh-backup-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
try {
    foreach ($i in $items) { Copy-Item $i $tmp -Recurse -Force }
    Remove-Item (Join-Path $tmp "data\logs") -Recurse -Force -ErrorAction SilentlyContinue
    Compress-Archive -Path (Join-Path $tmp "*") -DestinationPath $zip
} finally { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
Get-ChildItem $Destino -Filter "jobhunter-*.zip" | Sort-Object LastWriteTime -Descending |
    Select-Object -Skip $Mantener | Remove-Item -Force
Write-Host "Copia creada: $zip"
