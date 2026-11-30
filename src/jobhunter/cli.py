"""CLI de JobHunter (Typer)."""

from __future__ import annotations

import sys

import typer
from rich.console import Console

from jobhunter.config import get_paths, load_env
from jobhunter.log import configure_logging, get_logger

app = typer.Typer(help="JobHunter: asistente local de búsqueda de empleo.", no_args_is_help=True)
db_app = typer.Typer(help="Base de datos.", no_args_is_help=True)
app.add_typer(db_app, name="db")

# Windows: asegurar UTF-8 para ✓/✗ aunque la consola use otra página de códigos.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

console = Console(highlight=False)


@app.callback()
def main() -> None:
    paths = get_paths()
    level = load_env(paths.root).log_level
    # La consola es para la salida de los comandos: solo avisos salvo en DEBUG.
    console_level = "DEBUG" if level == "DEBUG" else "WARNING"
    configure_logging(level, log_dir=paths.log_dir, console_level=console_level)


@app.command()
def doctor() -> None:
    """Comprueba el entorno: Python, config, BD, Ollama, modelo, GPU y Playwright."""
    from jobhunter.doctor import CheckResult, DoctorContext, Status, run_checks

    icons = {
        Status.OK: "[green]✓[/]",
        Status.WARN: "[yellow]⚠[/]",
        Status.FAIL: "[red]✗[/]",
        Status.SKIP: "[dim]–[/]",
    }

    def show(r: CheckResult) -> None:
        console.print(f"{icons[r.status]} [bold]{r.name}[/]: {r.detail}")
        if r.fix and r.status in (Status.FAIL, Status.WARN):
            for line in r.fix.splitlines():
                console.print(f"    [cyan]→[/] {line}")

    console.print("[bold]JobHunter doctor[/]\n")
    ctx = DoctorContext(paths=get_paths())
    results = run_checks(ctx, on_result=show)
    fails = sum(r.status is Status.FAIL for r in results)
    warns = sum(r.status is Status.WARN for r in results)
    console.print()
    if fails:
        console.print(f"[red]{fails} error(es)[/], {warns} aviso(s).")
    else:
        console.print(f"[green]Todo correcto[/] ({warns} aviso(s)).")
    get_logger("doctor").info("doctor finished", fails=fails, warns=warns)
    raise typer.Exit(1 if fails else 0)


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Aplica las migraciones pendientes (alembic upgrade head)."""
    from jobhunter.db.migrate import current_revision, upgrade_head

    paths = get_paths()
    upgrade_head(paths.db_url, paths.root)
    console.print(f"[green]✓[/] BD en la revisión {current_revision(paths.db_url)}")
