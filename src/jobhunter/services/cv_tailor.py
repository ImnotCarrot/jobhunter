"""`cv tailor <job_id>`: CV adaptado → validación → PDF → ficheros + fila en `documents`.

Compartido por la CLI y la web. Si la validación final falla, NO se exporta el PDF (solo
report.json con el motivo). Los ficheros de `data/output/{job_id}/` se sobrescriben con la
última versión; el histórico queda en `documents` (snapshot + informe).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import AppConfig, get_paths
from jobhunter.cv.aliases import get_aliases
from jobhunter.cv.coverage import build_coverage
from jobhunter.cv.diff import build_diff
from jobhunter.cv.render import PdfRenderer, RenderResult, fit_and_render, open_renderer
from jobhunter.cv.tailor import (
    Candidate,
    JobInfo,
    TailorOptions,
    TailorResult,
    missing_offer_terms,
    prompt_versions,
    tailor_cv,
)
from jobhunter.cv.tailored import TailoredCV
from jobhunter.cv.validate import CVValidator, Limits, ValidationReport, Violation
from jobhunter.db.base import utcnow
from jobhunter.db.models import Document, DocumentKind, Job
from jobhunter.llm.base import LLMClient
from jobhunter.llm.errors import LLMError
from jobhunter.log import get_logger
from jobhunter.pipeline.analyze import analyze_jobs, load_requirements
from jobhunter.services.ranking import RankingError, build_match_context, load_profile_data

log = get_logger("cv.tailor")

RendererFactory = Callable[[], AbstractContextManager[PdfRenderer]]


class TailorError(Exception):
    """Falta algo para adaptar el CV; mensaje con la acción a seguir."""


@dataclass
class TailorOutput:
    job_id: int
    out_dir: Path
    exported: bool
    report: ValidationReport
    result: TailorResult
    coverage: dict[str, Any]
    files: dict[str, Path] = field(default_factory=dict)
    render: RenderResult | None = None
    document_id: int | None = None
    version: int | None = None
    notes: list[str] = field(default_factory=list)


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _make_validator(app_cfg, cv, facts, aliases, ctx, info: JobInfo) -> CVValidator:  # noqa: ANN001
    out_cfg = app_cfg.output
    limits = Limits(out_cfg.cv_bullet_max_chars, out_cfg.cv_summary_max_chars, out_cfg.cv_max_pages)
    return CVValidator(cv, facts, aliases, limits, job_company=info.company,
                       job_text=info.description,
                       offer_terms=missing_offer_terms(ctx, info))  # fmt: skip


@dataclass(frozen=True)
class TailorRequest:
    """Lo que elijo al pedir un CV: modo, idioma e indicación de enfoque."""

    mode: str | None = None  # light | full (por defecto, el de app.yaml)
    lang: str | None = None  # es | en (por defecto, el de la oferta)
    instructions: str = ""  # «destaca el backend»: orienta, no aporta hechos


def tailor_job(
    sf: sessionmaker[Session],
    job_id: int,
    request: TailorRequest | None = None,
    *,
    app_cfg: AppConfig,
    llm: LLMClient | None,
    data_dir: Path | None = None,
    renderer_factory: RendererFactory = open_renderer,
    progress: Callable[[str], None] | None = None,
) -> TailorOutput:
    """CV adaptado a una oferta → `data/output/<id>/` (PDF solo si pasa la validación)."""
    request = request or TailorRequest()
    started = time.perf_counter()
    data_dir = data_dir or get_paths().data_dir
    try:
        data = load_profile_data(data_dir)
    except RankingError as exc:
        raise TailorError(str(exc)) from None
    if data.cv is None:
        raise TailorError("Falta data/master_cv.yaml. Ejecuta: jobhunter cv import")
    cv, facts = data.cv, data.facts
    aliases = get_aliases()
    ctx = build_match_context(app_cfg, data)
    out_cfg = app_cfg.output
    notes = _ensure_analyzed(sf, job_id, llm, ctx, progress)
    info, job_meta = _job_info(sf, job_id)
    if info.req is None:
        notes.append("Oferta sin análisis LLM: requisitos detectados por reglas "
                     "(ejecuta `jobhunter jobs analyze --id N`).")  # fmt: skip

    validator = _make_validator(app_cfg, cv, facts, aliases, ctx, info)
    opts = TailorOptions(
        mode=(request.mode or out_cfg.cv_mode_default),  # type: ignore[arg-type]
        lang=request.lang,  # type: ignore[arg-type]
        use_llm=llm is not None,
        max_retries=app_cfg.llm.max_retries,
        temperature_write=out_cfg.cv_rewrite_temperature,
        instructions=request.instructions,
    )
    who = Candidate(cv, facts, aliases, ctx)
    result = tailor_cv(who, info, validator, llm, opts, progress)
    notes += result.notes
    report = validator.check_tailored(result.cv)

    out_dir = data_dir / "output" / str(job_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = TailorOutput(job_id, out_dir, False, report, result, {}, notes=notes)
    rr: RenderResult | None = None
    final_cv = result.cv
    if report.ok:
        if progress:
            progress("Generando el PDF…")
        with renderer_factory() as renderer:
            rr = fit_and_render(renderer, result.cv, max_pages=out_cfg.cv_max_pages,
                                min_font_pt=out_cfg.cv_min_font_pt)  # fmt: skip
        validator.check_pages(rr.pages, report)
        final_cv = rr.cv
    out.render = rr
    master_text = "\n".join(t for _, _, t in cv.iter_texts())
    out.coverage = build_coverage(ctx, info.req, final_cv, job_text=info.description,
                                  tech_months=validator.tech_months,
                                  master_text=master_text)  # fmt: skip
    model = (getattr(llm, "model", "") or None) if llm is not None else None
    pversion = prompt_versions() if llm is not None else None
    report_data = {
        "job": job_meta,
        "generated_at": utcnow().isoformat(timespec="seconds"),
        "exported": report.ok,
        "mode": final_cv.mode,
        "lang": final_cv.lang,
        "model": model,
        "prompt_version": pversion,
        "selection": result.selection_source,
        "llm_calls": result.llm_calls,
        "validation": report.as_dict(),
        "fallbacks": [o.__dict__ for o in result.fallbacks],
        "texts": [o.__dict__ for o in result.outcomes],
        "coverage": out.coverage,
        "render": _render_summary(rr, out_cfg.cv_max_pages),
        "notes": notes,
        "duration_s": round(time.perf_counter() - started, 2),
    }
    out.files = {"report": out_dir / "report.json"}
    if not report.ok:
        _write_json(out.files["report"], report_data)
        log.warning("cv tailor blocked", job_id=job_id, errors=len(report.errors))
        return out

    assert rr is not None
    _write_cv_files(out, rr, cv, final_cv, job_meta)
    _save_document(sf, out, final_cv, model, pversion)
    report_data["document"] = {"id": out.document_id, "version": out.version}
    _write_json(out.files["report"], report_data)
    out.exported = True
    log.info(
        "cv tailor done", job_id=job_id, version=out.version, pages=rr.pages,
        fallbacks=len(result.fallbacks), warnings=len(report.warnings), llm_calls=result.llm_calls,
    )  # fmt: skip
    return out


def _ensure_analyzed(
    sf: sessionmaker[Session], job_id: int, llm: LLMClient | None, ctx: Any,
    progress: Callable[[str], None] | None,
) -> list[str]:  # fmt: skip
    """Analiza la oferta con el LLM si aún no lo está. Devuelve avisos para el informe."""
    with sf() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise TailorError(f"No existe la oferta #{job_id}. Mira `jobhunter jobs rank`.")
        analyzed = load_requirements(job) is not None
    if analyzed or llm is None:
        return []
    if progress:
        progress("Analizando la oferta (no estaba analizada)…")
    try:
        rep = analyze_jobs(sf, llm, ctx, job_ids=[job_id])
    except LLMError as exc:
        return [f"No se pudo analizar la oferta ({type(exc).__name__})."]
    if rep.errors:
        return [f"No se pudo analizar la oferta: {rep.errors[0]['error']}"]
    return []


def _job_info(sf: sessionmaker[Session], job_id: int) -> tuple[JobInfo, dict[str, Any]]:
    with sf() as s:
        job = s.get(Job, job_id)
        assert job is not None
        req = load_requirements(job)
        info = JobInfo(job.id, job.title, job.company, job.description_text or "", req)
        meta = {"id": job.id, "title": job.title, "company": job.company, "url": job.url,
                "source": job.source}  # fmt: skip
    return info, meta


def _render_summary(rr: RenderResult | None, max_pages: int) -> dict[str, Any] | None:
    if rr is None:
        return None
    return {
        "pages": rr.pages, "max_pages": max_pages, "font_pt": rr.font_pt,
        "spacing": rr.spacing, "fits": rr.fits, "omitted": [o.model_dump() for o in rr.omitted],
    }  # fmt: skip


def _write_cv_files(
    out: TailorOutput, rr: RenderResult, master: Any, final_cv: Any, job_meta: dict[str, Any]
) -> None:
    """cv.pdf, cv.json (snapshot) y cv_diff.md."""
    files = out.files
    files |= {"pdf": out.out_dir / "cv.pdf", "json": out.out_dir / "cv.json",
              "diff": out.out_dir / "cv_diff.md"}  # fmt: skip
    files["pdf"].write_bytes(rr.pdf)
    _write_json(files["json"], final_cv.model_dump(mode="json"))
    files["diff"].write_text(build_diff(master, final_cv, job_meta), encoding="utf-8")


def _save_document(
    sf: sessionmaker[Session], out: TailorOutput, final_cv: Any, model: str | None,
    pversion: str | None,
) -> None:  # fmt: skip
    """Nueva versión del CV de esta oferta en la tabla `documents`."""
    with sf() as s:
        last = s.scalar(select(func.max(Document.version)).where(
            Document.job_id == out.job_id, Document.kind == DocumentKind.CV))  # fmt: skip
        doc = Document(
            job_id=out.job_id, kind=DocumentKind.CV, version=(last or 0) + 1,
            path_pdf=str(out.files["pdf"]), snapshot=final_cv.model_dump(mode="json"),
            model=model, prompt_version=pversion, validator_report=out.report.as_dict(),
        )  # fmt: skip
        s.add(doc)
        s.commit()
        out.document_id, out.version = doc.id, doc.version


# --------------------------------------------------------------------------- edición manual

EDITABLE_KINDS = ("summary", "bullet", "description")


@dataclass
class CVEditor:
    """CV adaptado ya exportado (cv.json) + su validador, para editar textos a mano.

    `check` revalida un texto en vivo (sin LLM); las violaciones son avisos: el candidato
    responde de lo que escribe (igual que `letter export`).
    """

    job_id: int
    out_dir: Path
    tcv: TailoredCV
    validator: CVValidator
    master: Any  # MasterCV
    job_meta: dict[str, Any]

    def texts(self) -> list[tuple[str, str, str]]:
        """(ruta, tipo, texto) de lo editable: resumen, bullets y descripciones."""
        return [(p, k, t.text) for p, k, t in self.tcv.iter_texts() if k in EDITABLE_KINDS]

    def check(self, path: str, text: str) -> list[Violation]:
        return self.validator.check_edit(self.tcv, path, " ".join(text.split()))


@dataclass
class ManualCVOutput:
    job_id: int
    report: ValidationReport
    files: dict[str, Path]
    pages: int
    document_id: int
    version: int


def open_cv_editor(
    sf: sessionmaker[Session], job_id: int, *, app_cfg: AppConfig, data_dir: Path | None = None
) -> CVEditor:
    data_dir = data_dir or get_paths().data_dir
    out_dir = data_dir / "output" / str(job_id)
    path = out_dir / "cv.json"
    if not path.is_file():
        raise TailorError(f"No hay CV adaptado para la oferta #{job_id}: genéralo primero.")
    tcv = TailoredCV.model_validate_json(path.read_text(encoding="utf-8"))
    try:
        data = load_profile_data(data_dir)
    except RankingError as exc:
        raise TailorError(str(exc)) from None
    if data.cv is None:
        raise TailorError("Falta data/master_cv.yaml. Ejecuta: jobhunter cv import")
    ctx = build_match_context(app_cfg, data)
    with sf() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise TailorError(f"No existe la oferta #{job_id}.")
        info = JobInfo(job.id, job.title, job.company, job.description_text or "",
                       load_requirements(job))  # fmt: skip
        meta = {"id": job.id, "title": job.title, "company": job.company, "url": job.url,
                "source": job.source}  # fmt: skip
    validator = _make_validator(app_cfg, data.cv, data.facts, get_aliases(), ctx, info)
    return CVEditor(job_id, out_dir, tcv, validator, data.cv, meta)


def export_manual_cv(
    sf: sessionmaker[Session],
    editor: CVEditor,
    edits: dict[str, str],
    *,
    app_cfg: AppConfig,
    renderer_factory: RendererFactory = open_renderer,
) -> ManualCVOutput:
    """Aplica los textos editados, revalida (avisos), re-renderiza y guarda una versión nueva."""
    tcv = editor.tcv.model_copy(deep=True)
    by_path = {p: t for p, k, t in tcv.iter_texts() if k in EDITABLE_KINDS}
    unknown = set(edits) - set(by_path)
    if unknown:
        raise TailorError(f"Textos desconocidos en el CV: {', '.join(sorted(unknown))}")
    for path, text in edits.items():
        clean = " ".join(text.split())
        t = by_path[path]
        if clean and clean != t.text:
            t.text, t.status = clean, "edited"
    report = editor.validator.check_tailored(tcv)
    for v in report.violations:  # en tu propio texto, todo son avisos
        if v.path in edits:
            v.severity = "warning"
    out_cfg = app_cfg.output
    with renderer_factory() as renderer:
        rr = fit_and_render(renderer, tcv, max_pages=out_cfg.cv_max_pages,
                            min_font_pt=out_cfg.cv_min_font_pt)  # fmt: skip
    editor.validator.check_pages(rr.pages, report)
    out_dir = editor.out_dir
    files = {"pdf": out_dir / "cv.pdf", "json": out_dir / "cv.json",
             "diff": out_dir / "cv_diff.md", "report": out_dir / "report.json"}  # fmt: skip
    files["pdf"].write_bytes(rr.pdf)
    _write_json(files["json"], rr.cv.model_dump(mode="json"))
    files["diff"].write_text(build_diff(editor.master, rr.cv, editor.job_meta), encoding="utf-8")
    with sf() as s:
        last = s.scalar(select(func.max(Document.version)).where(
            Document.job_id == editor.job_id, Document.kind == DocumentKind.CV))  # fmt: skip
        doc = Document(
            job_id=editor.job_id, kind=DocumentKind.CV, version=(last or 0) + 1,
            path_pdf=str(files["pdf"]), snapshot=rr.cv.model_dump(mode="json"),
            model="manual", prompt_version=None, validator_report=report.as_dict(),
        )  # fmt: skip
        s.add(doc)
        s.commit()
        doc_id, version = doc.id, doc.version
    old: dict[str, Any] = {}
    if files["report"].is_file():
        old = json.loads(files["report"].read_text(encoding="utf-8"))
    old.update({
        "generated_at": utcnow().isoformat(timespec="seconds"), "exported": True,
        "edited_by_hand": sorted(edits), "validation": report.as_dict(),
        "document": {"id": doc_id, "version": version},
    })  # fmt: skip
    _write_json(files["report"], old)
    editor.tcv = rr.cv
    log.info("cv manual export", job_id=editor.job_id, version=version, pages=rr.pages,
             warnings=len(report.warnings))  # fmt: skip
    return ManualCVOutput(editor.job_id, report, files, rr.pages, doc_id, version)
