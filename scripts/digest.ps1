<#
.SYNOPSIS
  Programa (o quita) el resumen diario como notificación de escritorio.

.DESCRIPTION
  La hora se lee de config/app.yaml (notifications.time) y requiere notifications.daily_digest: true.
  La tarea se ejecuta con tu usuario solo si has iniciado sesión (las notificaciones lo necesitan):
  abre la app en la bandeja, muestra el aviso y se cierra a los 30 s si no lo pulsas.
  Si la app ya está abierta, no hace falta la tarea: avisa ella misma a esa hora.

.EXAMPLE
  .\scripts\digest.ps1 -Install   # crea o actualiza la tarea diaria
  .\scripts\digest.ps1 -Now       # muestra el resumen ya (para probar)
  .\scripts\digest.ps1 -Status
  .\scripts\digest.ps1 -Remove
#>
[CmdletBinding(DefaultParameterSetName = 'Status')]
param(
    [Parameter(ParameterSetName = 'Install')][switch]$Install,
    [Parameter(ParameterSetName = 'Remove')][switch]$Remove,
    [Parameter(ParameterSetName = 'Status')][switch]$Status,
    [Parameter(ParameterSetName = 'Now')][switch]$Now,
    [string]$TaskName = 'JobHunter\DailyDigest'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$runner = Join-Path $root 'scripts\digest-task.ps1'

function Test-TaskExists {
    cmd /c "schtasks /Query /TN `"$TaskName`" >nul 2>&1"
    return $LASTEXITCODE -eq 0
}

switch ($PSCmdlet.ParameterSetName) {
    'Install' {
        Push-Location $root
        try {
            $enabled = (uv run python -m jobhunter config get notifications.daily_digest | Select-Object -Last 1).Trim()
            $time = (uv run python -m jobhunter config get notifications.time | Select-Object -Last 1).Trim()
        } finally { Pop-Location }
        if ($time -notmatch '^\d{2}:\d{2}$') { throw "No se pudo leer notifications.time (valor: '$time')." }
        if ($enabled -ne 'True') {
            Write-Warning "notifications.daily_digest está en false: actívalo en config/app.yaml (o en Ajustes) para recibir el aviso."
        }
        $tr = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`""
        if ($tr.Length -gt 261) { throw "La ruta del proyecto es demasiado larga para schtasks /TR." }
        schtasks /Create /TN $TaskName /TR $tr /SC DAILY /ST $time /F | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "schtasks /Create falló (código $LASTEXITCODE)." }
        Write-Host "✓ Tarea '$TaskName': resumen diario a las $time."
    }
    'Remove' {
        if (-not (Test-TaskExists)) { Write-Host "No existe la tarea '$TaskName'."; break }
        schtasks /Delete /TN $TaskName /F | Out-Host
        Write-Host "✓ Tarea '$TaskName' eliminada."
    }
    'Now' {
        Push-Location $root
        try { uv run python -m jobhunter.ui --digest } finally { Pop-Location }
    }
    'Status' {
        if (-not (Test-TaskExists)) {
            Write-Host "No existe la tarea '$TaskName'. Créala con: .\scripts\digest.ps1 -Install"
            break
        }
        schtasks /Query /TN $TaskName /V /FO LIST |
            Select-String -Pattern '^(TaskName|Nombre de tarea|Next Run Time|Hora próxima ejecución|Status|Estado|Last Run Time|Hora de la última ejecución|Last Result|Último resultado):' |
            ForEach-Object { $_.Line }
    }
}
exit 0
