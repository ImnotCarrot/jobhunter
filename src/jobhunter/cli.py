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
llm_app = typer.Typer(help="LLM local (Ollama): modelos y benchmark.", no_args_is_help=True)
app.add_typer(llm_app, name="llm")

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


def _load_app_or_exit():  # noqa: ANN202
    from jobhunter.config import ConfigError, load_app_config

    try:
        return load_app_config(get_paths().app_yaml)
    except ConfigError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None


@llm_app.command("models")
def llm_models() -> None:
    """Lista los modelos instalados en Ollama (como `ollama list`) con sus capacidades."""
    from jobhunter.llm.client import OllamaLLMClient
    from jobhunter.llm.errors import LLMError

    app_cfg = _load_app_or_exit()
    client = OllamaLLMClient(app_cfg.llm)
    try:
        models = client.installed_models()
        rows = [(m.model, (m.size or 0) / 1024**3, client.capabilities(m.model)) for m in models]
    except LLMError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    configured = {app_cfg.llm.generation_model, app_cfg.llm.embedding_model}
    for name, gb, caps in rows:
        mark = " [green](configurado)[/]" if name in configured or name.removesuffix(
            ":latest") in configured else ""  # fmt: skip
        console.print(f"• [bold]{name}[/] · {gb:.1f} GB · {', '.join(caps) or '?'}{mark}")
    if not rows:
        console.print("No hay modelos instalados. Usa `ollama pull <tag>`.")


@llm_app.command("bench")
def llm_bench(
    models: str = typer.Option(
        "", "--models", help="Tags separados por comas (p. ej. a,b,c). Vacío = todos los de "
        "generación instalados."
    ),  # fmt: skip
    runs: int = typer.Option(1, "--runs", min=1, max=5, help="Pasadas por oferta."),
    writing: bool = typer.Option(
        True, "--writing/--no-writing", help="Incluir muestras de redacción (con/sin thinking)."
    ),
) -> None:
    """Compara modelos (% JSON válido, precisión, tok/s, latencia). Informe en data/output/bench."""
    from jobhunter.llm.bench import BenchError, run_bench, write_report
    from jobhunter.llm.errors import LLMError

    app_cfg = _load_app_or_exit()
    paths = get_paths()
    requested = [m.strip() for m in models.split(",") if m.strip()] or None
    fixtures = paths.root / "tests" / "fixtures"
    try:
        with console.status("Benchmark en marcha…") as status:
            report = run_bench(
                app_cfg.llm,
                models=requested,
                jobs_dir=fixtures / "jobs",
                cv_path=fixtures / "master_cv.example.yaml",
                runs=runs,
                writing=writing,
                progress=lambda msg: status.update(msg),
            )
    except (BenchError, LLMError) as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    md, js = write_report(report, paths.data_dir / "output" / "bench")
    for r in report.results:
        if r.error:
            console.print(f"[red]✗[/] {r.model}: {r.error}")
            continue
        s = r.summary()
        console.print(
            f"[bold]{r.model}[/]: JSON 1.er intento {s['valid_first_pct']:.0f} % · final "
            f"{s['valid_final_pct']:.0f} % · campos {s['field_acc_pct']:.0f} % · skills ancladas "
            f"{s['grounded_pct']:.0f} % · {s['latency_mean_s']:.1f} s/oferta · "
            f"{s['tokens_per_s']:.1f} tok/s"
        )
    console.print(f"\nInforme: {md}\nDatos:   {js}")
