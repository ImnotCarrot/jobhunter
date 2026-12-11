"""Órdenes `llm`: modelos locales y benchmark."""

from __future__ import annotations

import typer

from jobhunter.cli.common import console, load_app_or_exit
from jobhunter.config import get_paths

llm_app = typer.Typer(help="LLM local (Ollama): modelos y benchmark.", no_args_is_help=True)


@llm_app.command("models")
def llm_models() -> None:
    """Lista los modelos instalados en Ollama (como `ollama list`) con sus capacidades."""
    from jobhunter.llm.client import OllamaLLMClient
    from jobhunter.llm.errors import LLMError

    app_cfg = load_app_or_exit()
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

    app_cfg = load_app_or_exit()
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
