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
    JobInfo,
    TailorOptions,
    TailorResult,
    missing_offer_terms,
    prompt_versions,
    tailor_cv,
)
from jobhunter.cv.validate import CVValidator, Limits, ValidationReport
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


def tailor_job(
    sf: sessionmaker[Session],
    job_id: int,
    *,
    app_cfg: AppConfig,
    llm: LLMClient | None,
    mode: str | None = None,
    lang: str | None = None,
    data_dir: Path | None = None,
    renderer_factory: RendererFactory = open_renderer,
    progress: Callable[[str], None] | None = None,
) -> TailorOutput:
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
    notes: list[str] = []

    with sf() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise TailorError(f"No existe la oferta #{job_id}. Mira `jobhunter jobs rank`.")
        analyzed = load_requirements(job) is not None
    if not analyzed and llm is not None:
        if progress:
            progress("Analizando la oferta (no estaba analizada)…")
        try:
            rep = analyze_jobs(sf, llm, ctx, job_ids=[job_id])
            if rep.errors:
                notes.append(f"No se pudo analizar la oferta: {rep.errors[0]['error']}")
        except LLMError as exc:
            notes.append(f"No se pudo analizar la oferta ({type(exc).__name__}).")
    with sf() as s:
        job = s.get(Job, job_id)
        assert job is not None
        req = load_requirements(job)
        info = JobInfo(job.id, job.title, job.company, job.description_text or "", req)
        job_meta = {"id": job.id, "title": job.title, "company": job.company, "url": job.url,
                    "source": job.source}  # fmt: skip
    if req is None:
        notes.append("Oferta sin análisis LLM: requisitos detectados por reglas "
                     "(ejecuta `jobhunter jobs analyze --id N`).")  # fmt: skip

    limits = Limits(out_cfg.cv_bullet_max_chars, out_cfg.cv_summary_max_chars, out_cfg.cv_max_pages)
    validator = CVValidator(cv, facts, aliases, limits, job_company=info.company,
                            job_text=info.description,
                            offer_terms=missing_offer_terms(ctx, info))  # fmt: skip
    opts = TailorOptions(
        mode=(mode or out_cfg.cv_mode_default),  # type: ignore[arg-type]
        lang=lang,  # type: ignore[arg-type]
        use_llm=llm is not None,
        max_retries=app_cfg.llm.max_retries,
        temperature_write=out_cfg.cv_rewrite_temperature,
    )
    result = tailor_cv(cv, facts, aliases, ctx, validator, info, llm, opts, progress)
    notes += result.notes
    report = validator.check_tailored(result.cv)

    out_dir = data_dir / "output" / str(job_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    model = (getattr(llm, "model", "") or None) if llm is not None else None
    pversion = prompt_versions() if llm is not None else None
    out = TailorOutput(job_id, out_dir, False, report, result, {}, notes=notes)

    rr: RenderResult | None = None
    if report.ok:
        if progress:
            progress("Generando el PDF…")
        with renderer_factory() as renderer:
            rr = fit_and_render(renderer, result.cv, max_pages=out_cfg.cv_max_pages,
                                min_font_pt=out_cfg.cv_min_font_pt)  # fmt: skip
        validator.check_pages(rr.pages, report)
        final_cv = rr.cv
    else:
        final_cv = result.cv
    out.render = rr
    master_text = "\n".join(t for _, _, t in cv.iter_texts())
    out.coverage = build_coverage(ctx, req, final_cv, job_text=info.description,
                                  tech_months=validator.tech_months,
                                  master_text=master_text)  # fmt: skip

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
        "render": None if rr is None else {
            "pages": rr.pages, "max_pages": out_cfg.cv_max_pages, "font_pt": rr.font_pt,
            "spacing": rr.spacing, "fits": rr.fits,
            "omitted": [o.model_dump() for o in rr.omitted],
        },
        "notes": notes,
        "duration_s": round(time.perf_counter() - started, 2),
    }  # fmt: skip
    files = {"report": out_dir / "report.json"}
    if not report.ok:
        _write_json(files["report"], report_data)
        out.files = files
        log.warning("cv tailor blocked", job_id=job_id, errors=len(report.errors))
        return out

    assert rr is not None
    files |= {"pdf": out_dir / "cv.pdf", "json": out_dir / "cv.json",
              "diff": out_dir / "cv_diff.md"}  # fmt: skip
    files["pdf"].write_bytes(rr.pdf)
    _write_json(files["json"], final_cv.model_dump(mode="json"))
    files["diff"].write_text(build_diff(cv, final_cv, job_meta), encoding="utf-8")

    with sf() as s:
        last = s.scalar(select(func.max(Document.version)).where(
            Document.job_id == job_id, Document.kind == DocumentKind.CV))  # fmt: skip
        doc = Document(
            job_id=job_id, kind=DocumentKind.CV, version=(last or 0) + 1,
            path_pdf=str(files["pdf"]), snapshot=final_cv.model_dump(mode="json"),
            model=model, prompt_version=pversion, validator_report=report.as_dict(),
        )  # fmt: skip
        s.add(doc)
        s.commit()
        out.document_id, out.version = doc.id, doc.version
    report_data["document"] = {"id": out.document_id, "version": out.version}
    _write_json(files["report"], report_data)
    out.exported = True
    out.files = files
    log.info(
        "cv tailor done", job_id=job_id, version=out.version, pages=rr.pages,
        fallbacks=len(result.fallbacks), warnings=len(report.warnings), llm_calls=result.llm_calls,
    )  # fmt: skip
    return out
