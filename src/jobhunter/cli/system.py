"""Órdenes de mantenimiento: doctor, base de datos y configuración."""

from __future__ import annotations

import typer

from jobhunter.cli.common import console, load_app_or_exit
from jobhunter.config import get_paths
from jobhunter.log import get_logger

db_app = typer.Typer(help="Base de datos.", no_args_is_help=True)
config_app = typer.Typer(help="Consultar la configuración.", no_args_is_help=True)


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


@config_app.command("get")
def config_get(
    key: str = typer.Argument(..., help="Ruta con puntos, p. ej. collection.schedule_hours"),
) -> None:
    """Imprime un valor de config/app.yaml (para scripts)."""
    app_cfg = load_app_or_exit()
    value: object = app_cfg
    for part in key.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif not part.startswith("_") and part in getattr(type(value), "model_fields", {}):
            value = getattr(value, part)
        else:
            console.print(f"[red]✗[/] Clave desconocida: {key}")
            raise typer.Exit(1)
    print(value)
