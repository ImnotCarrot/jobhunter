"""Órdenes `cv`: importar, validar, facts, entrevista y adaptar a una oferta."""

from __future__ import annotations

import typer

from jobhunter.cli.common import console, db_or_exit, load_app_or_exit
from jobhunter.config import get_paths

cv_app = typer.Typer(
    help="CV: importar, validar, facts, entrevista y adaptar a una oferta.", no_args_is_help=True
)


def _cv_paths():  # noqa: ANN202
    paths = get_paths()
    return paths, paths.data_dir / "master_cv.yaml", paths.data_dir / "facts.json"


@cv_app.command("import")
def cv_import(
    pdf: str = typer.Argument("", help="PDF del CV (por defecto, el único PDF de data/input/)."),
    force: bool = typer.Option(False, "--force", help="Sobrescribir master_cv.yaml (con .bak)."),
) -> None:
    """PDF -> data/master_cv.yaml con el LLM local (marca '# REVISAR' lo dudoso)."""
    from pathlib import Path

    from jobhunter.cv.importer import find_input_pdf, import_cv
    from jobhunter.cv.schema import CVError
    from jobhunter.llm.errors import LLMError
    from jobhunter.llm.factory import get_llm_client

    app_cfg = load_app_or_exit()
    paths, master, _ = _cv_paths()
    try:
        pdf_path = Path(pdf) if pdf else find_input_pdf(paths.data_dir / "input")
        client = get_llm_client(app_cfg)
        with console.status(f"Leyendo el CV con {client.model}…"):
            res = import_cv(
                client, pdf_path, master, paths.data_dir / "output" / "cv_pages",
                force=force, model_name=client.model,
            )  # fmt: skip
    except (CVError, LLMError) as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    c = res.counts
    console.print(f"[green]✓[/] {res.yaml_path}")
    console.print(
        f"  formación {c['education']} · experiencia {c['experience']} · proyectos "
        f"{c['projects']} · bullets {c['bullets']} · skills {c['skills']} · idiomas "
        f"{c['languages']} · certificaciones {c['certifications']}"
    )
    console.print(f"  páginas rasterizadas: {', '.join(str(p) for p in res.pages)}")
    if res.backup:
        console.print(f"  copia anterior: {res.backup}")
    mark = "[yellow]⚠[/]" if res.review_marks else "[green]✓[/]"
    console.print(f"{mark} {res.review_marks} campo(s) marcados con # REVISAR")
    console.print("Siguiente: revisa el YAML y ejecuta `jobhunter cv validate`.")


@cv_app.command("validate")
def cv_validate() -> None:
    """Valida data/master_cv.yaml (esquema) y avisa de huecos."""
    from jobhunter.cv.validate_master import validate_master

    _, master, _ = _cv_paths()
    report = validate_master(master)
    for e in report.errors:
        console.print(f"[red]✗[/] {e}")
    for w in report.warnings:
        console.print(f"[yellow]⚠[/] {w}")
    if report.errors:
        console.print()
        console.print(f"[red]{len(report.errors)} error(es)[/], {len(report.warnings)} aviso(s).")
        raise typer.Exit(1)
    console.print()
    console.print(
        f"[green]✓ Esquema válido[/] · {len(report.warnings)} aviso(s) · "
        f"{len(report.review_lines)} # REVISAR pendiente(s)."
    )


@cv_app.command("facts")
def cv_facts() -> None:
    """Genera data/facts.json (entidades permitidas) desde el CV maestro."""
    from jobhunter.cv.facts import generate_facts
    from jobhunter.cv.schema import CVError

    _, master, facts_path = _cv_paths()
    try:
        facts, notes = generate_facts(master, facts_path)
    except CVError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    for n in notes:
        console.print(f"[yellow]⚠[/] {n}")
    console.print(
        f"[green]✓[/] {facts_path}: {len(facts['technologies'])} tecnologías, "
        f"{len(facts['companies'])} empresas, {len(facts['institutions'])} centros, "
        f"{len(facts['numbers'])} cifras, {len(facts['certifications'])} certificaciones"
    )


@cv_app.command("questions")
def cv_questions() -> None:
    """Preguntas para enriquecer el CV maestro con información real que falta."""
    from jobhunter.cv.interview import build_questions
    from jobhunter.cv.schema import CVError, load_master_cv

    _, master, _ = _cv_paths()
    try:
        cv = load_master_cv(master)
    except CVError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    labels = {1: "[red]crítica[/]", 2: "[yellow]útil[/]", 3: "[dim]opcional[/]"}
    for i, q in enumerate(build_questions(cv), 1):
        console.print(f"{i}. {labels[q.priority]} [dim]({q.target})[/] {q.text}")


@cv_app.command("tailor")
def cv_tailor(
    job_id: int = typer.Argument(..., help="Id de la oferta (ver `jobs rank`)."),
    mode: str = typer.Option(None, "--mode", help="light | full (por defecto output."
                             "cv_mode_default)."),  # fmt: skip
    lang: str = typer.Option(None, "--lang", help="es | en (por defecto, el de la oferta)."),
    no_llm: bool = typer.Option(False, "--no-llm", help="Solo reglas: sin selección, resumen "
                                "ni traducción con el LLM."),  # fmt: skip
    note: str = typer.Option("", "--note", help="Indicación de enfoque («más corto», «destaca "
                             "el proyecto final»…); no aporta hechos."),  # fmt: skip
) -> None:
    """CV adaptado a una oferta: data/output/<id>/cv.pdf, cv.json, cv_diff.md, report.json."""
    from rich.markup import escape

    from jobhunter.cv.render import RenderError
    from jobhunter.llm.errors import LLMError
    from jobhunter.llm.factory import get_llm_client
    from jobhunter.services.cv_tailor import TailorError, TailorRequest, tailor_job

    if mode not in (None, "light", "full"):
        console.print("[red]✗[/] --mode debe ser light o full")
        raise typer.Exit(2)
    if lang not in (None, "es", "en"):
        console.print("[red]✗[/] --lang debe ser es o en")
        raise typer.Exit(2)
    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    llm = None if no_llm else get_llm_client(app_cfg, db_url=get_paths().db_url)
    try:
        with console.status("Preparando…") as st:
            request = TailorRequest(mode=mode, lang=lang, instructions=note)
            res = tailor_job(sf, job_id, request, app_cfg=app_cfg, llm=llm,
                             progress=lambda m: st.update(m))  # fmt: skip
    except (TailorError, RenderError, LLMError) as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None

    r = res.result
    cv = r.cv
    console.print(
        f"Oferta #{job_id} · modo {cv.mode} · idioma {cv.lang} · selección "
        f"{'LLM' if r.selection_source == 'llm' else 'reglas'} · {r.llm_calls} llamada(s) al LLM"
    )
    for n in res.notes:
        console.print(f"[yellow]⚠[/] {escape(n)}")
    for e in res.report.errors:
        console.print(f"[red]✗[/] \\[{e.rule}] {escape(e.path)}: {escape(e.reason)}")
    for w in res.report.warnings:
        console.print(f"[yellow]⚠[/] \\[{w.rule}] {escape(w.path)}: {escape(w.reason)}")
    for o in r.fallbacks:
        why = "; ".join(v["reason"] for v in o.violations)[:160]
        console.print(f"[yellow]⚠[/] {o.key}: se usa el texto original ({escape(why)})")
    if not res.exported:
        console.print(f"[red]✗ Validación fallida: no se exporta el PDF.[/] Detalle: "
                      f"{res.files['report']}")  # fmt: skip
        raise typer.Exit(1)
    changed = sum(o.status in ("rewritten", "translated") for o in r.outcomes)
    console.print(f"[green]✓ Validación anti-invención OK[/] · {changed} texto(s) adaptados · "
                  f"{len(r.fallbacks)} vuelta(s) al original")  # fmt: skip
    rr = res.render
    assert rr is not None
    fit = "[green]✓[/]" if rr.fits else "[yellow]⚠[/]"
    extra = f", {len(rr.omitted)} elemento(s) recortados" if rr.omitted else ""
    console.print(f"{fit} {rr.pages} página(s) · letra {rr.font_pt:g} pt{extra}")
    console.print("[bold]Cobertura de la oferta[/]")
    for line in res.coverage["summary"]:
        console.print(f"  · {escape(line)}")
    console.print(f"[green]✓[/] {res.out_dir} (versión {res.version}): cv.pdf, cv.json, "
                  "cv_diff.md, report.json")  # fmt: skip
