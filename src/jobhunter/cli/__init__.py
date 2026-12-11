"""CLI de JobHunter (Typer): un módulo por grupo de órdenes."""

from __future__ import annotations

import typer

from jobhunter.cli import cv, jobs, letter, llm, ranking, sources, system  # noqa: F401
from jobhunter.config import get_paths, load_env
from jobhunter.log import configure_logging

app = typer.Typer(help="JobHunter: asistente local de búsqueda de empleo.", no_args_is_help=True)
app.command()(system.doctor)
app.add_typer(system.db_app, name="db")
app.add_typer(llm.llm_app, name="llm")
app.add_typer(cv.cv_app, name="cv")
app.add_typer(letter.letter_app, name="letter")
app.add_typer(jobs.jobs_app, name="jobs")  # `ranking` añade analyze, rank, rate y weights
app.add_typer(sources.runs_app, name="runs")
app.add_typer(sources.sources_app, name="sources")
app.add_typer(system.config_app, name="config")


@app.callback()
def main() -> None:
    paths = get_paths()
    level = load_env(paths.root).log_level
    # La consola es para la salida de los comandos: solo avisos salvo en DEBUG.
    console_level = "DEBUG" if level == "DEBUG" else "WARNING"
    configure_logging(level, log_dir=paths.log_dir, console_level=console_level)
