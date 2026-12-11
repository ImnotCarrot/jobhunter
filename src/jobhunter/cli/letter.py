"""Órdenes `letter`: generar y exportar la carta."""

from __future__ import annotations

import typer

from jobhunter.cli.common import console, db_or_exit, load_app_or_exit
from jobhunter.config import get_paths

letter_app = typer.Typer(help="Carta de presentación: generar y exportar.", no_args_is_help=True)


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
    app_cfg = load_app_or_exit()
    sf = db_or_exit()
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

    app_cfg = load_app_or_exit()
    sf = db_or_exit()
    try:
        res = export_letter(sf, job_id, app_cfg=app_cfg)
    except (LetterError, RenderError) as exc:
        console.print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    console.print(f"Oferta #{job_id} · {res.words} palabras (texto editado por ti: los problemas "
                  "son avisos)")  # fmt: skip
    _show_letter_report(res)
    console.print(f"[green]✓[/] {res.out_dir} (versión {res.version}): letter.pdf, letter.docx")
