# Crea (o rehace) los accesos directos de JobHunter en el Escritorio y en el menu Inicio.
# Uso: .\scripts\shortcut.ps1

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$ico = Join-Path $root 'src\jobhunter\ui\assets\jobhunter.ico'

if (-not (Test-Path $pythonw)) {
    Write-Host 'No existe .venv. Ejecuta antes .\scripts\setup.ps1' -ForegroundColor Yellow
    exit 1
}

$shell = New-Object -ComObject WScript.Shell
$links = @('Desktop', 'Programs') | ForEach-Object {
    Join-Path ([Environment]::GetFolderPath($_)) 'JobHunter.lnk'
}
foreach ($path in $links) {
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $pythonw
    $link.Arguments = '-m jobhunter.ui'
    $link.WorkingDirectory = $root
    $link.IconLocation = "$ico,0"
    $link.Description = 'JobHunter'
    $link.Save()
}

Write-Host 'Accesos directos creados en el Escritorio y en el menu Inicio.'
