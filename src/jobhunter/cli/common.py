"""Lo que comparten las órdenes: la consola y la carga de configuración y BD."""

from __future__ import annotations

import sys

import typer
from rich.console import Console

from jobhunter.config import get_paths

# Windows: asegurar UTF-8 para ✓/✗ aunque la consola use otra página de códigos.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

console = Console(highlight=False)


def load_app_or_exit():  # noqa: ANN202
    from jobhunter.config import ConfigError, load_app_config

    try:
        return load_app_config(get_paths().app_yaml)
    except ConfigError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None


def db_or_exit():  # noqa: ANN202
    """Sessionmaker de la BD configurada; exige que las migraciones estén al día."""
    from jobhunter.db.migrate import current_revision, head_revision
    from jobhunter.db.session import make_engine, make_sessionmaker

    paths = get_paths()
    if current_revision(paths.db_url) != head_revision(paths.root):
        console.print("[red]✗[/] La BD no está al día. Ejecuta: jobhunter db upgrade")
        raise typer.Exit(1)
    return make_sessionmaker(make_engine(paths.db_url))


def local_time(dt) -> str:  # noqa: ANN001
    from jobhunter.pipeline.collect import aware

    return aware(dt).astimezone().strftime("%Y-%m-%d %H:%M") if dt else "—"


def split_values(values: list[str] | None) -> list[str]:
    return [p.strip() for v in values or [] for p in v.split(",") if p.strip()]
