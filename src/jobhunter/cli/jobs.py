"""Órdenes `jobs`: recolectar, listar, ver, añadir y completar ofertas."""

from __future__ import annotations

import sys
from typing import Annotated

import typer

from jobhunter.cli.common import console, db_or_exit, load_app_or_exit, local_time, split_values
from jobhunter.config import get_paths

jobs_app = typer.Typer(help="Ofertas: recolectar, listar, ver, añadir.", no_args_is_help=True)

_FETCH_KEYS = ("fetched", "new", "updated", "duplicate", "junior", "unknown", "mid", "senior",
               "relevant_new", "deactivated")  # fmt: skip
_FETCH_COLS = ("traídas", "nuevas", "act.", "dupl.", "jun", "unk", "mid", "sen", "relev",
               "inact")  # fmt: skip
_STATUS_COLOR = {"ok": "green", "partial": "yellow", "failed": "red", "skipped": "dim"}


@jobs_app.command("fetch")
def jobs_fetch(
    source: Annotated[
        list[str] | None,
        typer.Option("--source", "-s", help="Solo estas fuentes (repetible o con comas)."),
    ] = None,
) -> None:
    """Descarga ofertas nuevas de las fuentes activas y las clasifica."""
    from rich.table import Table

    from jobhunter.config import ConfigError
    from jobhunter.services.jobs import fetch_jobs

    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    try:
        with console.status("Recolectando ofertas…"):
            results = fetch_jobs(sf, app_cfg, split_values(source) or None)
    except (ValueError, ConfigError) as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None

    from rich import box

    t = Table(title="Recolección", box=box.SIMPLE_HEAD, padding=(0, 0), pad_edge=False)
    t.add_column("fuente", no_wrap=True)
    t.add_column("estado", no_wrap=True)
    for c in _FETCH_COLS:
        t.add_column(c, justify="right", no_wrap=True)
    tot = dict.fromkeys(_FETCH_KEYS, 0)
    for r in results:
        for k in _FETCH_KEYS:
            tot[k] += r.stats.get(k, 0)
        color = _STATUS_COLOR.get(r.status, "white")
        cells = [str(r.stats.get(k, 0)) for k in _FETCH_KEYS]
        t.add_row(r.source, f"[{color}]{r.status}[/]", *cells)
    t.add_row("[bold]total[/]", "", *[f"[bold]{tot[k]}[/]" for k in _FETCH_KEYS])
    console.print(t)
    for r in results:
        if r.note:
            console.print(f"[dim]– {r.source}: {r.note}[/]")
        for e in r.errors[:5]:
            scope = f" [{e['scope']}]" if e.get("scope") else ""
            console.print(f"[yellow]⚠[/] {r.source}{scope}: {e['error']}", markup=False)
        if len(r.errors) > 5:
            console.print(
                f"[yellow]⚠[/] {r.source}: … y {len(r.errors) - 5} error(es) más "
                "(ver `jobhunter runs list`)"
            )
    if results and all(r.status == "failed" for r in results):
        raise typer.Exit(1)


@jobs_app.command("list")
def jobs_list(
    new: bool = typer.Option(False, "--new", help="Solo las vistas por primera vez en --since."),
    since: str = typer.Option(
        None, "--since", help="Ventana para --new: 24h, 3d, 1w… (por defecto 24h)."
    ),
    seniority: Annotated[
        list[str] | None,
        typer.Option("--seniority", help="junior,mid,senior,unknown (separadas por comas)."),
    ] = None,
    source: Annotated[
        list[str] | None, typer.Option("--source", "-s", help="Filtrar por fuente.")
    ] = None,
    all_: bool = typer.Option(False, "--all", help="Incluir las no relevantes para mi perfil."),
    inactive: bool = typer.Option(False, "--inactive", help="Incluir ofertas inactivas."),
    duplicates: bool = typer.Option(False, "--duplicates", help="Incluir duplicadas."),
    limit: int = typer.Option(50, "--limit", "-n", min=1, max=2000),
) -> None:
    """Lista ofertas (por defecto: activas, relevantes y sin duplicados)."""
    from rich.markup import escape
    from rich.table import Table

    from jobhunter.db.models import Seniority
    from jobhunter.services.jobs import JobFilters, list_jobs, new_since

    try:
        levels = [Seniority(v.lower()) for v in split_values(seniority)] or None
        since_dt = new_since(since) if (new or since) else None
    except ValueError as exc:
        console.print(f"[red]✗[/] {exc} (seniority válidas: junior, mid, senior, unknown)")
        raise typer.Exit(1) from None
    sf = db_or_exit()
    f = JobFilters(
        new_since=since_dt, seniority=levels, sources=split_values(source) or None,
        include_irrelevant=all_, include_inactive=inactive, include_duplicates=duplicates,
        limit=limit,
    )  # fmt: skip
    with sf() as s:
        jobs = list_jobs(s, f)
        if not jobs:
            console.print("No hay ofertas con esos filtros.")
            return
        t = Table()
        for c in ("id", "exp.", "título", "empresa", "ubicación", "modo", "fuente", "visto"):
            t.add_column(c, overflow="fold")
        colors = {"junior": "green", "unknown": "cyan", "mid": "yellow", "senior": "red"}
        from jobhunter.pipeline.junior_filter import LABELS
        for j in jobs:
            flags = "" if j.is_active else " [dim](inactiva)[/]"
            t.add_row(
                str(j.id), f"[{colors[j.seniority.value]}]{LABELS[j.seniority]}[/]",
                escape(j.title) + flags, escape(j.company), escape(j.location or "—"),
                j.remote_type.value, j.source, local_time(j.first_seen_at),
            )  # fmt: skip
        console.print(t)
        console.print(f"[dim]{len(jobs)} oferta(s). Detalle: jobhunter jobs show <id>[/]")


@jobs_app.command("complete")
def jobs_complete(
    job_id: int = typer.Argument(..., help="Id de la oferta."),
    file: Annotated[
        str | None,
        typer.Option("--file", "-f", help="Fichero con el texto (si no, se lee de la entrada)."),
    ] = None,
    force: bool = typer.Option(False, "--force", help="Aceptar aunque el comienzo no coincida."),
) -> None:
    """Completa una descripción recortada (Adzuna) con el texto que copio de mi navegador."""
    from pathlib import Path

    from rich.markup import escape

    from jobhunter.llm.factory import get_llm_client
    from jobhunter.services.workflow import complete_and_analyze

    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    text = Path(file).read_text(encoding="utf-8") if file else sys.stdin.read()
    db_url = get_paths().db_url
    try:
        rep = complete_and_analyze(
            sf, app_cfg, job_id, text, force=force,
            llm=get_llm_client(app_cfg, db_url=db_url) if app_cfg.llm.generation_model else None,
            embedder=get_llm_client(app_cfg, use_db_cache=False),
        )  # fmt: skip
    except ValueError as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    r = rep.result
    console.print(f"[green]✓[/] #{r.job_id} {escape(r.title)}: "
                  f"{r.chars_before} → {r.chars_after} caracteres · seniority {r.seniority}")
    for note in rep.notes:
        console.print(f"  [yellow]![/] {escape(note)}")


@jobs_app.command("show")
def jobs_show(job_id: int = typer.Argument(..., help="Id de la oferta.")) -> None:
    """Ficha completa de una oferta."""
    from rich.markup import escape

    from jobhunter.db.models import Job
    from jobhunter.services.jobs import duplicates_of

    sf = db_or_exit()
    with sf() as s:
        j = s.get(Job, job_id)
        if j is None:
            console.print(f"[red]✗[/] No existe la oferta {job_id}.")
            raise typer.Exit(1)
        state = "activa" if j.is_active else "inactiva"
        rel = "relevante" if j.is_relevant else "no relevante"
        scope = f" ({j.scope})" if j.scope else ""
        console.print(f"[bold]#{j.id} {escape(j.title)}[/] — {escape(j.company)}")
        loc = escape(j.location or "ubicación desconocida")
        console.print(f"  {loc} · {j.remote_type.value} · {state}")
        reason = escape(j.seniority_reason or "")
        from jobhunter.pipeline.junior_filter import LABELS

        console.print(f"  Experiencia: [bold]{LABELS[j.seniority]}[/] — {reason}")
        console.print(f"  Perfil: {rel} — {escape(j.relevance_reason or '')}")
        console.print(f"  Fuente: {j.source}{escape(scope)} · id externo {escape(j.external_id)}")
        console.print(
            f"  Publicada: {local_time(j.posted_at)}"
            f" · vista por 1.ª vez {local_time(j.first_seen_at)}"
            f" · última {local_time(j.last_seen_at)}"
        )
        console.print(f"  URL: {j.url}", markup=False)
        if j.duplicate_of_id:
            console.print(f"  [yellow]Duplicada de #{j.duplicate_of_id}[/]")
        for d in duplicates_of(s, j.id):
            console.print(f"  También en: {d.source} (#{d.id}) {d.url}", markup=False)
        if j.user_feedback:
            console.print(f"  Tu valoración: [bold]{j.user_feedback.value}[/]")
        _show_analysis(j)
        console.print()
        console.print(j.description_text or "(sin descripción)", markup=False)


def _show_analysis(j) -> None:  # noqa: ANN001
    from rich.markup import escape

    from jobhunter.pipeline.analyze import load_requirements

    req = load_requirements(j)
    if req is not None:
        meta = j.analysis_meta or {}
        info = f"{meta.get('model', '?')}, prompt {meta.get('prompt_version', '?')}"
        console.print(f"\n[bold]Análisis LLM[/] [dim]({info}, {local_time(j.analyzed_at)})[/]")
        rows = [
            ("Must-have", ", ".join(req.must_have_skills) or "—"),
            ("Nice-to-have", ", ".join(req.nice_to_have_skills) or "—"),
            ("Años", "—" if req.min_years_experience is None else str(req.min_years_experience)),
            ("Idiomas", ", ".join(f"{x.lang}{f' {x.level}' if x.level else ''}"
                                  for x in req.spoken_languages) or "—"),
            ("Modalidad", f"{req.remote_type} · {req.location or '—'}"),
            ("Salario", "—" if req.salary_min is None and req.salary_max is None else
             f"{req.salary_min or '?'}–{req.salary_max or '?'} {req.salary_currency or ''}"),
            ("ATS", ", ".join(req.ats_keywords) or "—"),
        ]  # fmt: skip
        if req.noise != "none":
            rows.append(("Ruido", f"[yellow]{req.noise}[/]: {escape(req.noise_reason or '')}"))
        for k, v in rows:
            console.print(f"  {k}: {v if k == 'Ruido' else escape(v)}")
        for r in req.key_responsibilities:
            console.print(f"  · {escape(r)}")
    bd = j.score_breakdown
    if not bd:
        return
    if bd.get("excluded"):
        console.print(f"\n[bold]Puntuación[/]: [red]descartada[/] — "
                      f"{escape('; '.join(bd['excluded']))}")  # fmt: skip
        return
    console.print(f"\n[bold]Puntuación: {bd.get('score')}[/] [dim]({local_time(j.scored_at)}"
                  f"{'' if bd.get('analyzed') else ', sin análisis LLM'})[/]")  # fmt: skip
    for name, c in (bd.get("components") or {}).items():
        val = "—" if c.get("value") is None else f"{100 * c['value']:.0f}"
        console.print(f"  {name:<9} {val:>3} [dim](peso {c.get('weight', 0):.2f})[/] "
                      f"{escape(c.get('text', ''))}")  # fmt: skip
    for m in bd.get("multipliers") or []:
        console.print(f"  [yellow]×{m['factor']:g}[/] {escape(m['reason'])}")


@jobs_app.command("add")
def jobs_add(
    url: str = typer.Option(None, "--url", help="URL pública de la oferta."),
    text: str = typer.Option(None, "--text", help="Texto de la oferta ('-' = leer de stdin)."),
    title: str = typer.Option(None, "--title", help="Título (si no se detecta bien)."),
    company: str = typer.Option(None, "--company", help="Empresa (si no se detecta)."),
) -> None:
    """Añade una oferta a mano (fuente Manual) y la pasa por el mismo pipeline."""
    from rich.markup import escape

    from jobhunter.services.jobs import add_manual_job
    from jobhunter.sources.base import SourceError
    from jobhunter.sources.manual import ManualNeedsText

    if not url and text is None:
        console.print("[red]✗[/] Indica --url o --text (o --text - para pegarlo por stdin).")
        raise typer.Exit(2)
    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    body = (sys.stdin.read() if text == "-" else text) if text is not None else None
    try:
        res = add_manual_job(sf, app_cfg, url=url, text=body, title=title, company=company)
    except ManualNeedsText as exc:
        console.print(f"[yellow]⚠[/] {exc}")
        raise typer.Exit(3) from None
    except (SourceError, ValueError) as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    console.print(f"[green]✓[/] {res.verb}: #{res.job_id} {escape(res.title)} — "
                  f"{escape(res.company)}")  # fmt: skip
    console.print(f"  seniority {res.seniority}: {escape(res.seniority_reason)}")
    console.print(f"  perfil: {escape(res.relevance_reason)}")


@jobs_app.command("digest")
def jobs_digest(
    since: str = typer.Option("24h", "--since", help="Ventana de «nuevas» (p. ej. 24h, 3d)."),
) -> None:
    """Muestra el resumen diario en la consola (el aviso de escritorio lo da la app)."""
    from rich.markup import escape

    from jobhunter.services.digest import build_digest
    from jobhunter.services.jobs import new_since

    app_cfg = load_app_or_exit()
    d = build_digest(db_or_exit(), new_since(since),
                     stale_days=app_cfg.tracking.stale_applied_days)  # fmt: skip
    console.print(f"[bold]{escape(d.title)}[/]")
    console.print(escape(d.message))


@jobs_app.command("import-mail")
def jobs_import_mail() -> None:
    """Importa mis alertas de empleo del buzón (IMAP, solo lectura) a la fuente Manual."""
    from rich.markup import escape

    from jobhunter.services.mail_alerts import MailAlertsError, import_alerts

    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    try:
        with console.status("Leyendo el buzón…"):
            res = import_alerts(sf, app_cfg, force=True)
    except MailAlertsError as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    console.print(f"[green]✓[/] {res.summary()}.")
    if res.new:
        console.print("  Analízalas y puntúalas con: jobs pending")


def _run_workflow(kind: str) -> None:
    """`jobs search` / `jobs pending`: los mismos flujos que los botones de la app."""
    from rich.markup import escape

    from jobhunter.llm.factory import get_llm_client
    from jobhunter.services import workflow

    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    paths = get_paths()
    llm = (get_llm_client(app_cfg, db_url=paths.db_url)
           if app_cfg.llm.generation_model else None)  # fmt: skip
    flow = workflow.search_now if kind == "search" else workflow.process_pending
    with console.status("Empezando…") as st:
        rep = flow(sf, app_cfg, llm=llm, embedder=get_llm_client(app_cfg, use_db_cache=False),
                   progress=lambda msg: st.update(escape(msg)),
                   data_dir=paths.data_dir)  # fmt: skip
    parts = [f"{rep.mail_new} nueva(s) del correo"]
    if kind == "search":
        parts.insert(0, f"{rep.new} nueva(s) de las fuentes")
    parts += [f"{rep.analyzed} analizada(s)", f"{rep.scored} puntuada(s)"]
    console.print(f"[green]✓[/] {' · '.join(parts)}")
    if kind == "search" and rep.failed:
        console.print(f"  [yellow]![/] Fallaron: {', '.join(rep.failed)}")
    for note in rep.notes:
        console.print(f"  [yellow]![/] {escape(note)}")


@jobs_app.command("search")
def jobs_search() -> None:
    """Como «Buscar ahora»: correo → recolectar → analizar → puntuar (tarea programada)."""
    _run_workflow("search")


@jobs_app.command("pending")
def jobs_pending() -> None:
    """Como «Analizar pendientes»: correo → analizar todas las ofertas sin analizar → puntuar."""
    _run_workflow("pending")


@jobs_app.command("reclassify")
def jobs_reclassify() -> None:
    """Recalcula seniority y relevancia de todas las ofertas (tras cambiar profile.yaml)."""
    from jobhunter.pipeline.collect import Collector
    from jobhunter.services.jobs import load_search

    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    with console.status("Reclasificando…"):
        ch = Collector(sf, app_cfg, load_search()).reclassify_all()
    console.print(
        f"[green]✓[/] {ch['total']} ofertas: {ch['seniority']} cambian de seniority, "
        f"{ch['relevance']} de relevancia, {ch['cleaned']} descripciones sin clave de seguimiento."
    )
