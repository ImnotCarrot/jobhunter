<#
.SYNOPSIS
  Crea, consulta o borra la tarea del Programador de tareas que ejecuta `jobhunter jobs search` (correo, recolectar, analizar y puntuar).

.DESCRIPTION
  La frecuencia se lee de config/app.yaml (collection.schedule_hours). La tarea se ejecuta
  con tu usuario y solo cuando has iniciado sesión. No deja procesos residentes: cada
  ejecución lanza scripts/fetch-task.ps1, escribe en data/logs/schedule.log y termina.

.EXAMPLE
  .\scripts\schedule.ps1 -Install     # crea o actualiza la tarea
  .\scripts\schedule.ps1 -Status      # muestra estado y próxima ejecución
  .\scripts\schedule.ps1 -RunNow      # la lanza ya (para probar)
  .\scripts\schedule.ps1 -Remove      # la borra
#>
[CmdletBinding(DefaultParameterSetName = 'Status')]
param(
    [Parameter(ParameterSetName = 'Install')][switch]$Install,
    [Parameter(ParameterSetName = 'Remove')][switch]$Remove,
    [Parameter(ParameterSetName = 'Status')][switch]$Status,
    [Parameter(ParameterSetName = 'RunNow')][switch]$RunNow,
    [string]$TaskName = 'JobHunter\FetchJobs'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$runner = Join-Path $root 'scripts\fetch-task.ps1'

function Test-TaskExists {
    # cmd /c: en PowerShell 5.1 el stderr de un nativo con 'Stop' sería un error terminante.
    cmd /c "schtasks /Query /TN `"$TaskName`" >nul 2>&1"
    return $LASTEXITCODE -eq 0
}

switch ($PSCmdlet.ParameterSetName) {
    'Install' {
        Push-Location $root
        try {
            $hours = (uv run python -m jobhunter config get collection.schedule_hours | Select-Object -Last 1).Trim()
        } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0 -or $hours -notmatch '^\d+$') {
            throw "No se pudo leer collection.schedule_hours de config/app.yaml (valor: '$hours')."
        }
        $h = [int]$hours
        $tr = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`""
        if ($tr.Length -gt 261) { throw "La ruta del proyecto es demasiado larga para schtasks /TR." }
        $start = (Get-Date).AddMinutes(5).ToString('HH:mm')
        if ($h -ge 24) {
            $sched = @('/SC', 'DAILY', '/ST', $start)
        } else {
            $sched = @('/SC', 'HOURLY', '/MO', "$h", '/ST', $start)
        }
        schtasks /Create /TN $TaskName /TR $tr @sched /F | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "schtasks /Create falló (código $LASTEXITCODE)." }
        Write-Host "✓ Tarea '$TaskName': jobs search cada $h h (primera a las $start)."
        Write-Host "  Log: $root\data\logs\schedule.log"
    }
    'Remove' {
        if (-not (Test-TaskExists)) { Write-Host "No existe la tarea '$TaskName'."; break }
        schtasks /Delete /TN $TaskName /F | Out-Host
        Write-Host "✓ Tarea '$TaskName' eliminada."
    }
    'RunNow' {
        if (-not (Test-TaskExists)) { throw "No existe la tarea '$TaskName'. Usa -Install." }
        schtasks /Run /TN $TaskName | Out-Host
    }
    'Status' {
        if (-not (Test-TaskExists)) {
            Write-Host "No existe la tarea '$TaskName'. Créala con: .\scripts\schedule.ps1 -Install"
            break
        }
        schtasks /Query /TN $TaskName /V /FO LIST |
            Select-String -Pattern '^(TaskName|Nombre de tarea|Next Run Time|Hora próxima ejecución|Status|Estado|Last Run Time|Hora de la última ejecución|Last Result|Último resultado|Repeat: Every|Repetir: cada|Task To Run|Tarea que se ejecutará):' |
            ForEach-Object { $_.Line }
    }
}
exit 0
