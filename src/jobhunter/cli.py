"""CLI de JobHunter (Typer)."""

from __future__ import annotations

import sys
from typing import Annotated

import typer
from rich.console import Console

from jobhunter.config import get_paths, load_env
from jobhunter.log import configure_logging, get_logger

app = typer.Typer(help="JobHunter: asistente local de búsqueda de empleo.", no_args_is_help=True)
db_app = typer.Typer(help="Base de datos.", no_args_is_help=True)
app.add_typer(db_app, name="db")
llm_app = typer.Typer(help="LLM local (Ollama): modelos y benchmark.", no_args_is_help=True)
app.add_typer(llm_app, name="llm")
cv_app = typer.Typer(
    help="CV: importar, validar, facts, entrevista y adaptar a una oferta.", no_args_is_help=True
)
app.add_typer(cv_app, name="cv")
letter_app = typer.Typer(help="Carta de presentación: generar y exportar.", no_args_is_help=True)
app.add_typer(letter_app, name="letter")
jobs_app = typer.Typer(help="Ofertas: recolectar, listar, ver, añadir.", no_args_is_help=True)
app.add_typer(jobs_app, name="jobs")
runs_app = typer.Typer(help="Historial de ejecuciones de recolección.", no_args_is_help=True)
app.add_typer(runs_app, name="runs")
sources_app = typer.Typer(help="Fuentes de ofertas y descubrimiento de ATS.",
                          no_args_is_help=True)  # fmt: skip
app.add_typer(sources_app, name="sources")
config_app = typer.Typer(help="Consultar la configuración.", no_args_is_help=True)
app.add_typer(config_app, name="config")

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


# --------------------------------------------------------------------------- cv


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

    app_cfg = _load_app_or_exit()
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
    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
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


# --------------------------------------------------------------------------- letter


def _show_letter_report(res) -> None:  # noqa: ANN001
    from rich.markup import escape

    for n in res.notes:
        console.print(f"[yellow]⚠[/] {escape(n)}")
    nl = "\n      "
    for e in res.report.errors:
        where = f"{nl}«{escape(e.text)}»" if e.text else ""
        console.print(f"[red]✗[/] \\[{e.rule}] {escape(e.reason)}{where}")
    for w in res.report.warnings:
        where = f"{nl}«{escape(w.text)}»" if w.text else ""
        console.print(f"[yellow]⚠[/] \\[{w.rule}] {escape(w.reason)}{where}")


@letter_app.command("generate")
def letter_generate(
    job_id: int = typer.Argument(..., help="Id de la oferta (ver `jobs rank`)."),
    note: str = typer.Option("", "--note", help="Algo que sepas de la empresa, el nombre del "
                             "recruiter o por qué te interesa (la carta solo usa esto y la "
                             "oferta para hablar de la empresa)."),  # fmt: skip
    lang: str = typer.Option(None, "--lang", help="es | en (por defecto, el de la oferta)."),
    tone: str = typer.Option(None, "--tone", help="Tono, p. ej. «más formal», «cercano» "
                             "(por defecto letter.default_tone o el de voice.md)."),  # fmt: skip
    mode: str = typer.Option(None, "--mode", help="light | full, solo si hay que generar "
                             "antes el CV adaptado."),  # fmt: skip
) -> None:
    """Carta para una oferta: data/output/<id>/letter.md, letter.pdf, letter.docx."""
    from rich.markup import escape

    from jobhunter.cv.render import RenderError
    from jobhunter.llm.errors import LLMError
    from jobhunter.llm.factory import get_llm_client
    from jobhunter.services.letter import LetterError, LetterRequest, generate_letter_for_job

    if mode not in (None, "light", "full"):
        console.print("[red]✗[/] --mode debe ser light o full")
        raise typer.Exit(2)
    if lang not in (None, "es", "en"):
        console.print("[red]✗[/] --lang debe ser es o en")
        raise typer.Exit(2)
    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
    llm = get_llm_client(app_cfg, db_url=get_paths().db_url)
    try:
        with console.status("Preparando…") as st:
            request = LetterRequest(note=note, lang=lang, tone=tone, mode=mode)
            res = generate_letter_for_job(sf, job_id, request, app_cfg=app_cfg, llm=llm,
                                          progress=lambda m: st.update(m))  # fmt: skip
    except (LetterError, RenderError, LLMError) as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None

    r = res.result
    cv_txt = "CV adaptado existente" if res.cv_source == "existing" else "CV adaptado generado"
    calls = r.llm_calls if r else 0
    console.print(f"Oferta #{job_id} · idioma {res.lang} · {cv_txt} · {calls} llamada(s) al "
                  f"LLM · {res.words} palabras")  # fmt: skip
    _show_letter_report(res)
    if not res.exported:
        console.print(f"[red]✗ Validación fallida: no se exportan PDF ni DOCX.[/] Edita "
                      f"{res.files['md']} (frases marcadas ⟦…⟧) y ejecuta "
                      f"`jobhunter letter export {job_id}`.")  # fmt: skip
        raise typer.Exit(1)
    console.print(f"[green]✓ Validación OK[/] · {res.pages} página(s)")
    console.print(f"[green]✓[/] {res.out_dir} (versión {res.version}): letter.md, letter.pdf, "
                  "letter.docx, letter_report.json")  # fmt: skip


@letter_app.command("export")
def letter_export(job_id: int = typer.Argument(..., help="Id de la oferta.")) -> None:
    """Regenera letter.pdf y letter.docx desde letter.md editado a mano (valida, sin bloquear)."""
    from rich.markup import escape

    from jobhunter.cv.render import RenderError
    from jobhunter.services.letter import LetterError, export_letter

    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
    try:
        res = export_letter(sf, job_id, app_cfg=app_cfg)
    except (LetterError, RenderError) as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    console.print(f"Oferta #{job_id} · {res.words} palabras (texto editado por ti: los problemas "
                  "son avisos)")  # fmt: skip
    _show_letter_report(res)
    console.print(f"[green]✓[/] {res.out_dir} (versión {res.version}): letter.pdf, letter.docx")


# --------------------------------------------------------------------------- jobs / runs / sources


def _db_or_exit():  # noqa: ANN202
    """Sessionmaker de la BD configurada; exige que las migraciones estén al día."""
    from jobhunter.db.migrate import current_revision, head_revision
    from jobhunter.db.session import make_engine, make_sessionmaker

    paths = get_paths()
    if current_revision(paths.db_url) != head_revision(paths.root):
        console.print("[red]✗[/] La BD no está al día. Ejecuta: jobhunter db upgrade")
        raise typer.Exit(1)
    return make_sessionmaker(make_engine(paths.db_url))


def _local(dt) -> str:  # noqa: ANN001
    from jobhunter.pipeline.collect import aware

    return aware(dt).astimezone().strftime("%Y-%m-%d %H:%M") if dt else "—"


def _split(values: list[str] | None) -> list[str]:
    return [p.strip() for v in values or [] for p in v.split(",") if p.strip()]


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

    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
    try:
        with console.status("Recolectando ofertas…"):
            results = fetch_jobs(sf, app_cfg, _split(source) or None)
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
        levels = [Seniority(v.lower()) for v in _split(seniority)] or None
        since_dt = new_since(since) if (new or since) else None
    except ValueError as exc:
        console.print(f"[red]✗[/] {exc} (seniority válidas: junior, mid, senior, unknown)")
        raise typer.Exit(1) from None
    sf = _db_or_exit()
    f = JobFilters(
        new_since=since_dt, seniority=levels, sources=_split(source) or None,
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
                j.remote_type.value, j.source, _local(j.first_seen_at),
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

    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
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

    sf = _db_or_exit()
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
            f"  Publicada: {_local(j.posted_at)} · vista por 1.ª vez {_local(j.first_seen_at)}"
            f" · última {_local(j.last_seen_at)}"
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
        console.print(f"\n[bold]Análisis LLM[/] [dim]({info}, {_local(j.analyzed_at)})[/]")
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
    console.print(f"\n[bold]Puntuación: {bd.get('score')}[/] [dim]({_local(j.scored_at)}"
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
    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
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


@jobs_app.command("weights")
def jobs_weights(
    action: str = typer.Argument("show", help="show | train | reset"),
) -> None:
    """Pesos del ranking aprendidos de tus like/dislike: ver, entrenar o restablecer."""
    from jobhunter.services import learning

    if action not in ("show", "train", "reset"):
        console.print("[red]✗[/] Acción: show, train o reset.")
        raise typer.Exit(2)
    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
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


@jobs_app.command("digest")
def jobs_digest(
    since: str = typer.Option("24h", "--since", help="Ventana de «nuevas» (p. ej. 24h, 3d)."),
) -> None:
    """Muestra el resumen diario en la consola (el aviso de escritorio lo da la app)."""
    from rich.markup import escape

    from jobhunter.services.digest import build_digest
    from jobhunter.services.jobs import new_since

    app_cfg = _load_app_or_exit()
    d = build_digest(_db_or_exit(), new_since(since),
                     stale_days=app_cfg.tracking.stale_applied_days)  # fmt: skip
    console.print(f"[bold]{escape(d.title)}[/]")
    console.print(escape(d.message))


@jobs_app.command("import-mail")
def jobs_import_mail() -> None:
    """Importa mis alertas de empleo del buzón (IMAP, solo lectura) a la fuente Manual."""
    from rich.markup import escape

    from jobhunter.services.mail_alerts import MailAlertsError, import_alerts

    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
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

    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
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

    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
    with console.status("Reclasificando…"):
        ch = Collector(sf, app_cfg, load_search()).reclassify_all()
    console.print(
        f"[green]✓[/] {ch['total']} ofertas: {ch['seniority']} cambian de seniority, "
        f"{ch['relevance']} de relevancia, {ch['cleaned']} descripciones sin clave de seguimiento."
    )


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

    app_cfg = _load_app_or_exit()
    try:
        since_dt = new_since(since) if (new or since) else None
    except ValueError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    sf = _db_or_exit()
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

    app_cfg = _load_app_or_exit()
    sf = _db_or_exit()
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
    sf = _db_or_exit()
    try:
        job = rate_job(sf, job_id, value)
    except KeyError:
        console.print(f"[red]✗[/] No existe la oferta {job_id}.")
        raise typer.Exit(1) from None
    label = {"like": "[green]like[/]", "dislike": "[red]dislike[/]", "clear": "sin valorar"}
    console.print(f"[green]✓[/] #{job.id} {escape(job.title)} — {escape(job.company)}: "
                  f"{label[value]}")  # fmt: skip


@runs_app.command("list")
def runs_list(limit: int = typer.Option(20, "--limit", "-n", min=1, max=500)) -> None:
    """Últimas ejecuciones por fuente, con sus números y errores."""
    from rich.markup import escape
    from rich.table import Table

    from jobhunter.services.jobs import list_runs

    sf = _db_or_exit()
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
            str(r.id), r.source, _local(r.started_at)[5:], dur, r.status or "—", str(r.fetched),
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

    app_cfg = _load_app_or_exit()
    enabled = set(app_cfg.collection.enabled_sources)
    companies = load_companies()
    sf = _db_or_exit()
    with sf() as s:
        summary = source_summary(s)
    for name in sorted(KNOWN_SOURCES):
        mark = "[green]●[/]" if name in enabled else "[dim]○[/]"
        info = summary.get(name, {})
        extra = ""
        if name in ATS_SOURCES or name in EXTRA_ATS_SOURCES:
            extra = f" · {sum(c.ats == name for c in companies)} empresa(s)"
        last = info.get("last_run")
        last_txt = f" · última: {_local(last.started_at)} ({last.status})" if last else ""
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

    atss = _split(ats) or None
    options = [*ATS_SOURCES, *EXTRA_ATS_SOURCES]
    bad = [a for a in atss or [] if a not in options]
    if bad:
        console.print(
            f"[red]✗[/] ATS desconocido: {', '.join(bad)}. Opciones: {', '.join(options)}"
        )
        raise typer.Exit(2)
    app_cfg = _load_app_or_exit()
    slugs = _split(slug) or slug_variants(company)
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

    app_cfg = _load_app_or_exit()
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

    sf = _db_or_exit()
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


@config_app.command("get")
def config_get(
    key: str = typer.Argument(..., help="Ruta con puntos, p. ej. collection.schedule_hours"),
) -> None:
    """Imprime un valor de config/app.yaml (para scripts)."""
    app_cfg = _load_app_or_exit()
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
