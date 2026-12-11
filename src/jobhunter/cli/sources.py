"""Órdenes `sources` y `runs`: fuentes de ofertas y su historial."""

from __future__ import annotations

from typing import Annotated

import typer

from jobhunter.cli.common import console, db_or_exit, load_app_or_exit, local_time, split_values

sources_app = typer.Typer(help="Fuentes de ofertas y descubrimiento de ATS.",
                          no_args_is_help=True)  # fmt: skip

runs_app = typer.Typer(help="Historial de ejecuciones de recolección.", no_args_is_help=True)


@runs_app.command("list")
def runs_list(limit: int = typer.Option(20, "--limit", "-n", min=1, max=500)) -> None:
    """Últimas ejecuciones por fuente, con sus números y errores."""
    from rich.markup import escape
    from rich.table import Table

    from jobhunter.services.jobs import list_runs

    sf = db_or_exit()
    with sf() as s:
        runs = list_runs(s, limit)
    if not runs:
        console.print("Todavía no hay ejecuciones. Prueba: jobhunter jobs fetch")
        return
    from rich import box

    t = Table(box=box.SIMPLE_HEAD, padding=(0, 0), pad_edge=False)
    for c in ("id", "fuente", "inicio", "s", "estado", "traídas", "nuevas", "act", "jun", "unk"):
        t.add_column(c, no_wrap=True, justify="left" if c in ("fuente", "estado") else "right")
    notes: list[str] = []
    for r in runs:
        st = r.stats or {}
        dur = "—"
        if r.finished_at and r.started_at:
            dur = f"{(r.finished_at - r.started_at).total_seconds():.0f}"
        errs = r.errors or []
        if errs:
            first = f"{errs[0].get('scope') or ''} {errs[0].get('error', '')}".strip()
            more = f" (+{len(errs) - 1})" if len(errs) > 1 else ""
            notes.append(f"#{r.id} {r.source}: {escape(first[:150])}{more}")
        t.add_row(
            str(r.id), r.source, local_time(r.started_at)[5:], dur, r.status or "—", str(r.fetched),
            str(r.new), str(r.updated), str(st.get("junior", 0)), str(st.get("unknown", 0)),
        )  # fmt: skip
    console.print(t)
    for n in notes:
        console.print(f"[yellow]⚠[/] {n}")


@sources_app.command("list")
def sources_list() -> None:
    """Fuentes disponibles, si están activas en app.yaml y su última ejecución."""
    from jobhunter.services.jobs import source_summary
    from jobhunter.sources.companies import load_companies
    from jobhunter.sources.registry import ATS_SOURCES, EXTRA_ATS_SOURCES, KNOWN_SOURCES

    app_cfg = load_app_or_exit()
    enabled = set(app_cfg.collection.enabled_sources)
    companies = load_companies()
    sf = db_or_exit()
    with sf() as s:
        summary = source_summary(s)
    for name in sorted(KNOWN_SOURCES):
        mark = "[green]●[/]" if name in enabled else "[dim]○[/]"
        info = summary.get(name, {})
        extra = ""
        if name in ATS_SOURCES or name in EXTRA_ATS_SOURCES:
            extra = f" · {sum(c.ats == name for c in companies)} empresa(s)"
        last = info.get("last_run")
        last_txt = f" · última: {local_time(last.started_at)} ({last.status})" if last else ""
        console.print(f"{mark} {name}{extra} · {info.get('active', 0)} activas{last_txt}")


@sources_app.command("discover")
def sources_discover(
    company: str = typer.Argument(..., help="Nombre de la empresa."),
    ats: Annotated[list[str] | None, typer.Option("--ats", help="Limitar a estos ATS.")] = None,
    slug: Annotated[
        list[str] | None, typer.Option("--slug", help="Probar solo estos slugs.")
    ] = None,
    site: Annotated[
        str | None,
        typer.Option("--site", help="Web de la empresa: se buscan enlaces a su ATS (robots.txt)."),
    ] = None,
) -> None:
    """Prueba variantes de slug en cada ATS y muestra cuáles devuelven ofertas."""
    from datetime import date

    from rich.markup import escape

    from jobhunter.sources.discover import discover, slug_variants
    from jobhunter.sources.http import build_http_client
    from jobhunter.sources.registry import ATS_SOURCES, EXTRA_ATS_SOURCES

    atss = split_values(ats) or None
    options = [*ATS_SOURCES, *EXTRA_ATS_SOURCES]
    bad = [a for a in atss or [] if a not in options]
    if bad:
        console.print(
            f"[red]✗[/] ATS desconocido: {', '.join(bad)}. Opciones: {', '.join(options)}"
        )
        raise typer.Exit(2)
    app_cfg = load_app_or_exit()
    slugs = split_values(slug) or slug_variants(company)
    n_ats = len(atss or ATS_SOURCES)
    console.print(f"Probando {len(slugs)} slug(s) × {n_ats} ATS: {', '.join(slugs)}")
    with build_http_client(app_cfg.collection) as http, console.status("…") as st:
        rep = discover(http, company, ats=atss, slugs=slugs, site=site, progress=st.update)
    if not rep.hits:
        console.print(
            f"[yellow]Sin resultados[/] para «{escape(company)}» en {rep.tried} pruebas. "
            "Usa la fuente Manual o prueba --slug con otra variante."
        )
    today = date.today().isoformat()
    for h in rep.hits:
        who = f" · la API dice «{escape(h.api_company_name)}»" if h.api_company_name else ""
        who += f" · vía {h.via}"
        more = "" if h.complete else "+"
        console.print(
            f"[green]✓[/] [bold]{h.ats}[/] slug [bold]{h.slug}[/]: {h.count}{more} ofertas "
            f"({h.spain_or_remote} en España/remoto){who}"
        )
        for title in h.sample_titles:
            console.print(f"    · {escape(title)}")
        line = f'- {{ name: "{company}", ats: {h.ats}, slug: "{h.slug}", verified: "{today}" }}'
        console.print(f"    {line}", markup=False, style="dim")
    for a, sl in rep.empty:
        console.print(f"[dim]○ {a}/{sl}: la cuenta existe pero no tiene ofertas publicadas[/]")
    for a, sl, err in rep.errors:
        console.print(f"[yellow]⚠[/] {a}/{sl}: {escape(err)}")
    if rep.hits:
        console.print(
            "\nComprueba que las ofertas son de esa empresa y copia la línea a "
            "config/companies.yaml (o usa: sources add \"<empresa>\" <ats> <slug>). "
            "No se ha escrito nada."
        )


@sources_app.command("add")
def sources_add(
    company: str = typer.Argument(..., help="Nombre de la empresa."),
    ats: str = typer.Argument(..., help="ATS (greenhouse, lever, ashby…)."),
    slug: str = typer.Argument(..., help="Slug verificado con `sources discover`."),
    yes: bool = typer.Option(False, "--yes", "-y", help="No pedir confirmación."),
) -> None:
    """Añade una empresa a config/companies.yaml tras comprobar que su ATS responde."""
    from rich.markup import escape

    from jobhunter.config import ConfigError
    from jobhunter.services.companies import add_company, discover_company

    app_cfg = load_app_or_exit()
    rep = discover_company(app_cfg, company, ats=[ats], slugs=[slug])
    hit = next((h for h in rep.hits if h.ats == ats and h.slug == slug), None)
    if hit is None:
        console.print(f"[red]✗[/] {ats}/{slug} no devuelve ofertas: no se añade.")
        raise typer.Exit(1)
    sample = escape("; ".join(hit.sample_titles))
    console.print(f"{ats}/{slug}: {hit.count} ofertas, p. ej. {sample}")
    if not yes and not typer.confirm(f"¿Añadir «{company}» a config/companies.yaml?"):
        raise typer.Exit(0)
    try:
        add_company(company, ats, slug)
    except ConfigError as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    console.print("[green]✓[/] Añadida. Se usará en el próximo `jobs fetch`.")


@sources_app.command("prune")
def sources_prune(
    days: int = typer.Option(30, "--days", min=1, help="Ventana en días."),
    apply: bool = typer.Option(False, "--apply", help="Retirar las propuestas (pide confirmar)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="No pedir confirmación."),
) -> None:
    """Empresas de companies.yaml que no han dado ofertas de tu nivel en N días."""
    from rich.markup import escape
    from rich.table import Table

    from jobhunter.services.companies import company_yields, retire_companies
    from jobhunter.sources.companies import load_companies

    sf = db_or_exit()
    yields = company_yields(sf, load_companies(), days=days)
    t = Table(title=f"Aportación por empresa (últimos {days} días)")
    for col in ("Empresa", "ATS", "Vistas", "Relevantes", "Tu nivel", "Propuesta"):
        t.add_column(col)
    for y in yields:
        if y.prune:
            verdict = "[red]retirar[/]"
        else:
            verdict = "[dim]reciente[/]" if y.too_new and y.junior == 0 else "mantener"
        t.add_row(escape(y.company.name), y.company.ats, str(y.seen), str(y.relevant),
                  str(y.junior), verdict)  # fmt: skip
    console.print(t)
    victims = [y.company for y in yields if y.prune]
    console.print(
        f"{len(victims)} empresa(s) sin ofertas junior/sin especificar/mid relevantes. "
        "«Reciente» = verificada hace menos de la ventana: aún no se juzga."
    )
    if not victims or not apply:
        if victims:
            console.print("Para retirarlas (se comentan en companies.yaml, no se borran): --apply")
        return
    if not yes and not typer.confirm(f"¿Retirar {len(victims)} empresa(s) de companies.yaml?"):
        raise typer.Exit(0)
    n = retire_companies(victims)
    console.print(f"[green]✓[/] {n} retirada(s). Para recuperar una, quita el «# [retirada …]».")
