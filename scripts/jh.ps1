# Atajo para la CLI: .\scripts\jh.ps1 doctor  ==  uv run python -m jobhunter doctor
# (Smart App Control bloquea jobhunter.exe, por eso no se usa "uv run jobhunter".)
Set-Location (Join-Path $PSScriptRoot '..')
uv run python -m jobhunter @args
exit $LASTEXITCODE
