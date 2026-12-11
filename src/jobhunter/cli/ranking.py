"""Órdenes `jobs` de análisis y ranking: analyze, rank, rate y weights."""

from __future__ import annotations

from typing import Annotated

import typer

from jobhunter.cli.common import console, db_or_exit, load_app_or_exit
from jobhunter.cli.jobs import jobs_app
from jobhunter.config import get_paths


def _ranking_ctx(app_cfg):  # noqa: ANN001, ANN202
    from jobhunter.services.ranking import (
        RankingError,
        build_match_context,
        load_profile_data,
    )

    try:
        data = load_profile_data()
    except RankingError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    return data, build_match_context(app_cfg, data)


@jobs_app.command("analyze")
def jobs_analyze(
    new: bool = typer.Option(False, "--new", help="Solo las vistas por primera vez en --since."),
    since: str = typer.Option(None, "--since", help="Ventana para --new (por defecto 24h)."),
    limit: int = typer.Option(
        None, "--limit", "-n", min=1, help="Máx. ofertas (por defecto matching.top_n_for_llm_"
        "analysis)."
    ),  # fmt: skip
    job_id: Annotated[
        list[int] | None, typer.Option("--id", help="Analizar estas ofertas (repetible).")
    ] = None,
    force: bool = typer.Option(False, "--force", help="Reanalizar aunque ya estén al día."),
) -> None:
    """Extrae los requisitos de las ofertas que pasan el filtro duro con el LLM local."""
    from rich.markup import escape

    from jobhunter.llm.errors import LLMError
    from jobhunter.llm.factory import get_llm_client
    from jobhunter.pipeline.analyze import analyze_jobs
    from jobhunter.services.jobs import new_since

    app_cfg = load_app_or_exit()
    try:
        since_dt = new_since(since) if (new or since) else None
    except ValueError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    sf = db_or_exit()
    _, ctx = _ranking_ctx(app_cfg)
    client = get_llm_client(app_cfg, db_url=get_paths().db_url)
    try:
        with console.status("Seleccionando ofertas…") as st:
            rep = analyze_jobs(
                sf, client, ctx, limit=limit, since=since_dt, job_ids=job_id or None,
                force=force,
                progress=lambda i, n, j: st.update(
                    f"Analizando {i}/{n} con {client.model}: {escape(j.title[:60])}"
                ),
            )  # fmt: skip
    except LLMError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    console.print(
        f"[green]✓[/] Analizadas {rep.analyzed} ({rep.from_cache} desde caché) · candidatas "
        f"{rep.candidates} · ya al día {rep.fresh} · fuera del top {rep.remaining} · "
        f"descartadas tras el análisis {rep.excluded_after}"
    )
    for e in rep.errors:
        console.print(f"[yellow]⚠[/] #{e['job_id']}: {escape(e['error'])}")
    console.print(f"[dim]Modelo {rep.model} · prompt {rep.prompt_version}. "
                  "Siguiente: jobhunter jobs rank[/]")  # fmt: skip
    if rep.errors and not rep.analyzed:
        raise typer.Exit(1)


@jobs_app.command("rank")
def jobs_rank(
    top: int = typer.Option(20, "--top", "-n", min=1, max=500, help="Cuántas mostrar."),
    embed: bool = typer.Option(True, "--embed/--no-embed", help="Similitud por embeddings."),
    include_disliked: bool = typer.Option(
        False, "--include-disliked", help="Mostrar también las marcadas con dislike."
    ),
) -> None:
    """Puntúa las ofertas (0–100) y muestra el top con el motivo."""
    from rich import box
    from rich.markup import escape
    from rich.table import Table

    from jobhunter.llm.cache import LLMCache
    from jobhunter.llm.factory import get_llm_client
    from jobhunter.services.ranking import rank_jobs

    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    data, ctx = _ranking_ctx(app_cfg)
    embedder = get_llm_client(app_cfg, use_db_cache=False) if embed else None
    with console.status("Puntuando ofertas…"):
        rep = rank_jobs(
            sf, ctx, cv=data.cv, embedder=embedder, embed_model=app_cfg.llm.embedding_model,
            cache=LLMCache(sf), top=top, include_disliked=include_disliked,
        )  # fmt: skip
    if not rep.rows:
        console.print("No hay ofertas que pasen el filtro duro. Prueba `jobhunter jobs fetch` o "
                      "revisa config/profile.yaml.")  # fmt: skip
    else:
        t = Table(box=box.SIMPLE_HEAD, padding=(0, 1), pad_edge=False)
        t.add_column("#", justify="right", no_wrap=True)
        t.add_column("pts", justify="right", no_wrap=True)
        t.add_column("id", justify="right", no_wrap=True)
        t.add_column("empresa", overflow="fold", max_width=16)
        t.add_column("título", overflow="fold", max_width=44)
        t.add_column("motivo", overflow="fold")
        for i, r in enumerate(rep.rows, 1):
            color = "green" if r.score >= 70 else "yellow" if r.score >= 50 else "red"
            fb = {"like": " [green]+1[/]", "dislike": " [red]-1[/]"}.get(r.feedback or "", "")
            t.add_row(str(i), f"[{color}]{r.score:.0f}[/]", str(r.job_id), escape(r.company),
                      escape(r.title) + fb, escape(r.short))  # fmt: skip
        console.print(t)
    console.print(
        f"[dim]{rep.scored} puntuadas · {rep.excluded} descartadas por el filtro duro"
        + (f" · {rep.hidden_disliked} ocultas por dislike" if rep.hidden_disliked else "")
        + ". Detalle: jobhunter jobs show <id>[/]"
    )
    if rep.unanalyzed:
        console.print(f"[yellow]⚠[/] {rep.unanalyzed} sin análisis LLM (puntuación por reglas): "
                      "jobhunter jobs analyze")  # fmt: skip
    if rep.embed_note:
        console.print(f"[yellow]⚠[/] {escape(rep.embed_note)}")


@jobs_app.command("rate")
def jobs_rate(
    job_id: int = typer.Argument(..., help="Id de la oferta."),
    value: str = typer.Argument(..., help="like | dislike | clear"),
) -> None:
    """Guarda tu valoración de una oferta (dislike la oculta del ranking)."""
    from rich.markup import escape

    from jobhunter.services.ranking import rate_job

    value = value.strip().lower()
    if value not in ("like", "dislike", "clear"):
        console.print("[red]✗[/] Valor no válido: usa like, dislike o clear.")
        raise typer.Exit(2)
    sf = db_or_exit()
    try:
        job = rate_job(sf, job_id, value)
    except KeyError:
        console.print(f"[red]✗[/] No existe la oferta {job_id}.")
        raise typer.Exit(1) from None
    label = {"like": "[green]like[/]", "dislike": "[red]dislike[/]", "clear": "sin valorar"}
    console.print(f"[green]✓[/] #{job.id} {escape(job.title)} — {escape(job.company)}: "
                  f"{label[value]}")  # fmt: skip


@jobs_app.command("weights")
def jobs_weights(
    action: str = typer.Argument("show", help="show | train | reset"),
) -> None:
    """Pesos del ranking aprendidos de tus like/dislike: ver, entrenar o restablecer."""
    from jobhunter.services import learning

    if action not in ("show", "train", "reset"):
        console.print("[red]✗[/] Acción: show, train o reset.")
        raise typer.Exit(2)
    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    if action == "reset":
        had = learning.reset_weights()
        console.print("[green]✓[/] Pesos aprendidos borrados." if had
                      else "No había pesos aprendidos.")  # fmt: skip
        console.print("  Re-puntúa con: jobs rank")
        return
    if action == "train":
        try:
            lw = learning.train_weights(sf, app_cfg)
        except learning.LearningError as exc:
            console.print(f"[yellow]⚠[/] {exc}")
            raise typer.Exit(1) from None
        console.print(f"[green]✓[/] Entrenado con {lw.n} valoraciones ({lw.likes} +, "
                      f"{lw.dislikes} −); acierto sobre ellas {lw.accuracy:.0%}.")  # fmt: skip
        console.print("  Re-puntúa con: jobs rank")
    lw = learning.load_learned_weights()
    likes, dislikes = learning.rating_counts(sf)
    console.print(f"Valoraciones utilizables: {likes} «me gusta», {dislikes} «no me gusta» "
                  f"(mínimo {learning.MIN_RATINGS})")  # fmt: skip
    if lw is None:
        console.print("Sin pesos aprendidos: se usan los de config/app.yaml.")
    off = " [yellow](desactivados: use_learned_weights)[/]"
    on = "" if app_cfg.matching.use_learned_weights else off
    console.print(f"{'factor':<10} {'config':>7} {'aprendido':>10}{on}")
    for k in learning.FEATURES:
        base = app_cfg.matching.weights.model_dump()[k]
        new = f"{lw.weights[k]:>10.3f}" if lw else f"{'—':>10}"
        console.print(f"{k:<10} {base:>7.3f} {new}")
