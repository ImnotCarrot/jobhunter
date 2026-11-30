"""Permite `python -m jobhunter ...` (necesario si Smart App Control bloquea jobhunter.exe)."""

from jobhunter.cli import app

app(prog_name="jobhunter")
