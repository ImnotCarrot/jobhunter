"""`letter generate <job_id>` y `letter export <job_id>` (compartido por la CLI y la web).

- Usa el CV ya adaptado a la oferta (data/output/{id}/cv.json); si no existe, o está en otro
  idioma, lo genera antes con `tailor_job`.
- Si la validación falla NO se exportan letter.pdf ni letter.docx: queda letter.md con las
  frases problemáticas marcadas ⟦…⟧ y letter_report.json con el motivo.
- `export` revalida un letter.md editado a mano y genera PDF/DOCX: las violaciones son avisos,
  no bloquean (yo respondo de lo que escribo), igual que la edición manual del CV.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import AppConfig, get_paths
from jobhunter.cv.aliases import get_aliases
from jobhunter.cv.render import open_renderer
from jobhunter.cv.tailor import JobInfo, missing_offer_terms, offer_lang
from jobhunter.cv.tailored import TailoredCV
from jobhunter.cv.validate import ValidationReport, Violation
from jobhunter.db.base import utcnow
from jobhunter.db.models import Document, DocumentKind, Job
from jobhunter.letter.generate import (
    LetterContext,
    LetterGenerationError,
    LetterOptions,
    LetterResult,
    generate_letter,
    offer_text,
    prompt_versions,
)
from jobhunter.letter.model import LetterBody, from_markdown, to_markdown
from jobhunter.letter.render import build_docx, build_header, render_pdf
from jobhunter.letter.validate import (
    LetterRules,
    LetterSources,
    LetterValidator,
    mark_problems,
    quoted_phrases,
)
from jobhunter.llm.base import LLMClient
from jobhunter.log import get_logger
from jobhunter.pipeline.analyze import load_requirements
from jobhunter.services.cv_tailor import (
    RendererFactory,
    TailorError,
    TailorRequest,
    tailor_job,
)
from jobhunter.services.ranking import RankingError, build_match_context, load_profile_data

log = get_logger("letter")


class LetterError(Exception):
    """Falta algo para la carta; mensaje con la acción a seguir."""


@dataclass
class LetterOutput:
    job_id: int
    out_dir: Path
    exported: bool
    report: ValidationReport
    body: LetterBody
    lang: str
    words: int
    cv_source: str  # existing | generated
    result: LetterResult | None = None
    files: dict[str, Path] = field(default_factory=dict)
    pages: int | None = None
    document_id: int | None = None
    version: int | None = None
    notes: list[str] = field(default_factory=list)


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def read_voice(config_dir: Path) -> str:
    p = config_dir / "voice.md"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _job_sources_text(job: JobInfo) -> str:
    """Texto de la oferta que la carta puede citar (descripción + análisis)."""
    return offer_text(job, max_chars=100_000)


@dataclass
class _Env:
    cv: Any
    facts: dict[str, Any]
    profile: Any
    ctx: Any
    info: JobInfo
    job_meta: dict[str, Any]


def _load_env(sf: sessionmaker[Session], job_id: int, app_cfg: AppConfig, data_dir: Path) -> _Env:
    try:
        data = load_profile_data(data_dir)
    except RankingError as exc:
        raise LetterError(str(exc)) from None
    if data.cv is None:
        raise LetterError("Falta data/master_cv.yaml. Ejecuta: jobhunter cv import")
    with sf() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise LetterError(f"No existe la oferta #{job_id}. Mira `jobhunter jobs rank`.")
        info = JobInfo(
            job.id, job.title, job.company, job.description_text or "", load_requirements(job)
        )
        meta = {
            "id": job.id,
            "title": job.title,
            "company": job.company,
            "url": job.url,
            "source": job.source,
        }
    return _Env(data.cv, data.facts, data.profile, build_match_context(app_cfg, data), info, meta)


def _validator(
    env: _Env, app_cfg: AppConfig, tailored: TailoredCV, note: str, voice: str
) -> LetterValidator:
    cfg = app_cfg.letter
    cand = env.profile.candidate
    src = LetterSources(
        company=env.info.company,
        title=env.info.title,
        job_text=_job_sources_text(env.info),
        note=note,
        tailored=tailored,
        extra_facts=[cand.availability] if cand.availability else [],
        voice=voice,
        offer_terms=missing_offer_terms(env.ctx, env.info),
    )
    return LetterValidator(
        env.cv,
        env.facts,
        get_aliases(),
        src,
        LetterRules(
            min_words=cfg.min_words,
            max_words=cfg.max_words,
            length_tolerance=cfg.length_tolerance,
            banned_phrases=tuple(banned_phrases(app_cfg, voice)),
            company_claim_max_novel=cfg.company_claim_max_novel,
        ),
    )


def banned_phrases(app_cfg: AppConfig, voice: str) -> list[str]:
    return list(dict.fromkeys([*app_cfg.letter.banned_phrases, *quoted_phrases(voice)]))


def _load_tailored(sf: sessionmaker[Session], job_id: int, out_dir: Path) -> TailoredCV | None:
    p = out_dir / "cv.json"
    if not p.is_file():
        return None
    with sf() as s:
        has_doc = s.scalar(
            select(func.count(Document.id)).where(
                Document.job_id == job_id, Document.kind == DocumentKind.CV
            )
        )
    if not has_doc:
        return None
    try:
        return TailoredCV.model_validate_json(p.read_text(encoding="utf-8"))
    except ValueError:
        return None


def _save_outputs(
    sf: sessionmaker[Session],
    out: LetterOutput,
    env: _Env,
    tailored: TailoredCV,
    report_data: dict[str, Any],
    *,
    renderer_factory: RendererFactory,
    today: date | None,
) -> None:
    """letter.pdf + letter.docx y una versión nueva en `documents`."""
    model = report_data.get("model")
    pversion = report_data.get("prompt_version", "manual")  # "manual": editada a mano
    files = out.files
    header = build_header(tailored, env.info.company, env.info.title, out.lang, today)
    with renderer_factory() as renderer:
        pdf, pages = render_pdf(renderer, out.body, header, out.lang)
    files["pdf"] = out.out_dir / "letter.pdf"
    files["docx"] = out.out_dir / "letter.docx"
    files["pdf"].write_bytes(pdf)
    files["docx"].write_bytes(build_docx(out.body, header, out.lang))
    out.pages = pages
    if pages > 1:
        out.notes.append(f"La carta ocupa {pages} páginas (lo normal es 1).")
    snapshot = {
        "job": env.job_meta,
        "lang": out.lang,
        "body": out.body.model_dump(),
        "words": out.words,
    }
    with sf() as s:
        last = s.scalar(
            select(func.max(Document.version)).where(
                Document.job_id == out.job_id, Document.kind == DocumentKind.LETTER
            )
        )
        doc = Document(
            job_id=out.job_id,
            kind=DocumentKind.LETTER,
            version=(last or 0) + 1,
            path_pdf=str(files["pdf"]),
            snapshot=snapshot,
            model=model,
            prompt_version=pversion,
            validator_report=out.report.as_dict(),
        )
        s.add(doc)
        s.commit()
        out.document_id, out.version = doc.id, doc.version
    report_data["document"] = {"id": out.document_id, "version": out.version}
    report_data["pages"] = pages


@dataclass(frozen=True)
class LetterRequest:
    """Lo que elijo al pedir una carta."""

    note: str = ""  # algo que sé de la empresa o del puesto (única fuente sobre la empresa)
    lang: str | None = None  # es | en (por defecto, el de la oferta)
    tone: str | None = None  # por defecto, `letter.default_tone`
    mode: str | None = None  # modo del CV, si hay que generarlo antes


def generate_letter_for_job(
    sf: sessionmaker[Session],
    job_id: int,
    request: LetterRequest | None = None,
    *,
    app_cfg: AppConfig,
    llm: LLMClient | None,
    data_dir: Path | None = None,
    config_dir: Path | None = None,
    renderer_factory: RendererFactory = open_renderer,
    progress: Callable[[str], None] | None = None,
    today: date | None = None,
) -> LetterOutput:
    """Carta para una oferta → `data/output/<id>/` (PDF y DOCX solo si pasa la validación)."""
    if llm is None:
        raise LetterError("La carta necesita el LLM local (no hay modo solo reglas).")
    request = request or LetterRequest()
    started = time.perf_counter()
    paths = get_paths()
    data_dir = data_dir or paths.data_dir
    config_dir = config_dir or paths.config_dir
    env = _load_env(sf, job_id, app_cfg, data_dir)
    out_dir = data_dir / "output" / str(job_id)
    notes: list[str] = []

    target_lang = request.lang or offer_lang(env.info)
    tailored = _load_tailored(sf, job_id, out_dir)
    cv_source = "existing"
    if tailored is None or tailored.lang != target_lang:
        why = (
            "no había CV adaptado"
            if tailored is None
            else (f"el CV adaptado está en «{tailored.lang}» y la carta va en «{target_lang}»")
        )
        if progress:
            progress(f"Generando el CV adaptado ({why})…")
        cv_request = TailorRequest(mode=request.mode, lang=target_lang)
        tailored = _tailor_first(sf, job_id, cv_request, app_cfg, llm, data_dir,
                                 renderer_factory, progress)  # fmt: skip
        cv_source = "generated"
        notes.append(f"CV adaptado generado antes de la carta ({why}).")
        env = _load_env(sf, job_id, app_cfg, data_dir)  # el análisis puede haberse hecho ahora

    note = (request.note or "").strip()
    tone = request.tone
    voice = read_voice(config_dir)
    if not voice.strip():
        notes.append("config/voice.md no existe o está vacío: la carta no conoce tu estilo.")
    validator = _validator(env, app_cfg, tailored, note, voice)
    cfg = app_cfg.letter
    lctx = LetterContext(
        job=env.info,
        lang=target_lang,
        tailored=tailored,
        voice=voice,
        note=note,  # type: ignore[arg-type]
        tone=(tone or cfg.default_tone).strip(),
        missing=missing_offer_terms(env.ctx, env.info),
        availability=env.profile.candidate.availability,
        banned=banned_phrases(app_cfg, voice),
        min_words=cfg.min_words,
        max_words=cfg.max_words,
    )
    opts = LetterOptions(
        max_retries=app_cfg.llm.max_retries,
        temperature_draft=cfg.temperature_draft,
        temperature_critique=cfg.temperature_critique,
        temperature_revise=cfg.temperature_revise,
    )
    try:
        res = generate_letter(lctx, llm, validator, opts, progress)
    except LetterGenerationError as exc:
        raise LetterError(str(exc)) from None
    notes += res.notes

    out_dir.mkdir(parents=True, exist_ok=True)
    model = getattr(llm, "model", "") or None
    pversion = prompt_versions()
    out = LetterOutput(
        job_id,
        out_dir,
        False,
        res.report,
        res.body,
        target_lang,
        res.body.word_count(),
        cv_source,
        res,
        notes=notes,
    )
    md_body = res.body if res.report.ok else mark_problems(res.body, res.report)
    footer = "" if res.report.ok else _problems_comment(res.report)
    files = {
        "md": out_dir / "letter.md",
        "json": out_dir / "letter.json",
        "report": out_dir / "letter_report.json",
    }
    files["md"].write_text(to_markdown(md_body, _md_header(job_id), footer), encoding="utf-8")
    _write_json(
        files["json"],
        {
            "job": env.job_meta,
            "lang": target_lang,
            "note": note,
            "tone": lctx.tone,
            "body": res.body.model_dump(),
            "draft": res.draft.model_dump(),
        },
    )
    out.files = files
    report_data: dict[str, Any] = {
        "job": env.job_meta,
        "generated_at": utcnow().isoformat(timespec="seconds"),
        "exported": res.report.ok,
        "lang": target_lang,
        "model": model,
        "prompt_version": pversion,
        "cv_source": cv_source,
        "llm_calls": res.llm_calls,
        "words": out.words,
        "validation": res.report.as_dict(),
        "critique": res.critique,
        "stages": [s.__dict__ for s in res.stages],
        "notes": notes,
    }
    if res.report.ok:
        _save_outputs(sf, out, env, tailored, report_data,
                      renderer_factory=renderer_factory, today=today)  # fmt: skip
        out.exported = True
    report_data["duration_s"] = round(time.perf_counter() - started, 2)
    _write_json(files["report"], report_data)
    log.info(
        "letter done",
        job_id=job_id,
        exported=out.exported,
        words=out.words,
        errors=len(res.report.errors),
        llm_calls=res.llm_calls,
    )
    return out


def _tailor_first(
    sf: sessionmaker[Session],
    job_id: int,
    request: TailorRequest,
    app_cfg: AppConfig,
    llm: LLMClient,
    data_dir: Path,
    renderer_factory: RendererFactory,
    progress: Callable[[str], None] | None,
) -> TailoredCV:
    """Genera el CV adaptado que necesita la carta (en su idioma)."""
    try:
        t = tailor_job(sf, job_id, request, app_cfg=app_cfg, llm=llm, data_dir=data_dir,
                       renderer_factory=renderer_factory, progress=progress)  # fmt: skip
    except TailorError as exc:
        raise LetterError(str(exc)) from None
    if not t.exported:
        raise LetterError(
            "El CV adaptado no pasa la validación, así que no se genera la "
            f"carta. Detalle: {t.files.get('report')}"
        )
    return t.render.cv if t.render else t.result.cv


def export_letter(
    sf: sessionmaker[Session],
    job_id: int,
    *,
    app_cfg: AppConfig,
    data_dir: Path | None = None,
    config_dir: Path | None = None,
    renderer_factory: RendererFactory = open_renderer,
    today: date | None = None,
) -> LetterOutput:
    """letter.md editado a mano → validación (avisos) → letter.pdf + letter.docx."""
    paths = get_paths()
    data_dir = data_dir or paths.data_dir
    config_dir = config_dir or paths.config_dir
    out_dir = data_dir / "output" / str(job_id)
    md, meta_path = out_dir / "letter.md", out_dir / "letter.json"
    if not md.is_file() or not meta_path.is_file():
        raise LetterError(
            f"No hay carta para la oferta #{job_id}. Ejecuta: jobhunter letter generate {job_id}"
        )
    env = _load_env(sf, job_id, app_cfg, data_dir)
    tailored = _load_tailored(sf, job_id, out_dir)
    if tailored is None:
        raise LetterError(
            f"Falta el CV adaptado de la oferta #{job_id}. Ejecuta: jobhunter cv tailor {job_id}"
        )
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    try:
        body = from_markdown(md.read_text(encoding="utf-8")).clean()
    except ValueError as exc:
        raise LetterError(f"letter.md: {exc}") from None
    voice = read_voice(config_dir)
    note = meta.get("note", "")
    report = _validator(env, app_cfg, tailored, note, voice).check(body)
    for v in report.violations:  # edición manual: aviso, no bloqueo
        v.severity = "warning"
    lang = meta.get("lang") or tailored.lang
    out = LetterOutput(
        job_id,
        out_dir,
        False,
        report,
        body,
        lang,
        body.word_count(),
        "existing",
        files={"md": md, "json": meta_path, "report": out_dir / "letter_report.json"},
    )
    meta["body"] = body.model_dump()
    meta["edited"] = True
    _write_json(meta_path, meta)
    report_data: dict[str, Any] = {
        "job": env.job_meta,
        "generated_at": utcnow().isoformat(timespec="seconds"),
        "exported": True,
        "lang": lang,
        "model": None,
        "edited_by_user": True,
        "words": out.words,
        "validation": report.as_dict(),
    }
    _save_outputs(sf, out, env, tailored, report_data,
                  renderer_factory=renderer_factory, today=today)  # fmt: skip
    out.exported = True
    _write_json(out.files["report"], report_data)
    return out


# --------------------------------------------------------------------------- edición en la UI


def _letter_paths(job_id: int, data_dir: Path | None) -> tuple[Path, Path]:
    out_dir = (data_dir or get_paths().data_dir) / "output" / str(job_id)
    return out_dir / "letter.md", out_dir / "letter.json"


def read_letter_md(job_id: int, *, data_dir: Path | None = None) -> str | None:
    md, _ = _letter_paths(job_id, data_dir)
    return md.read_text(encoding="utf-8") if md.is_file() else None


def save_letter_md(job_id: int, text: str, *, data_dir: Path | None = None) -> Path:
    """Guarda el texto editado; valida que se pueda leer (saludo, párrafos, despedida)."""
    try:
        from_markdown(text).clean()
    except ValueError as exc:
        raise LetterError(f"letter.md: {exc}") from None
    md, _ = _letter_paths(job_id, data_dir)
    if not md.parent.is_dir():
        raise LetterError(f"No hay carta para la oferta #{job_id}: genérala primero.")
    md.write_text(text, encoding="utf-8")
    return md


def letter_checker(
    sf: sessionmaker[Session],
    job_id: int,
    *,
    app_cfg: AppConfig,
    data_dir: Path | None = None,
    config_dir: Path | None = None,
) -> Callable[[str], ValidationReport]:
    """Validador listo para revalidar en vivo el texto de letter.md (sin LLM, sin escribir).

    Las violaciones se devuelven como avisos: en tu propio texto no bloquean la exportación.
    """
    paths = get_paths()
    data_dir = data_dir or paths.data_dir
    config_dir = config_dir or paths.config_dir
    out_dir = data_dir / "output" / str(job_id)
    _, meta_path = _letter_paths(job_id, data_dir)
    if not meta_path.is_file():
        raise LetterError(f"No hay carta para la oferta #{job_id}: genérala primero.")
    env = _load_env(sf, job_id, app_cfg, data_dir)
    tailored = _load_tailored(sf, job_id, out_dir)
    if tailored is None:
        raise LetterError(f"Falta el CV adaptado de la oferta #{job_id}.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    validator = _validator(env, app_cfg, tailored, meta.get("note", ""), read_voice(config_dir))

    def check(text: str) -> ValidationReport:
        try:
            body = from_markdown(text).clean()
        except ValueError as exc:
            return ValidationReport([Violation("format", "letter", "", str(exc), "warning")])
        rep = validator.check(body)
        for v in rep.violations:
            v.severity = "warning"
        return rep

    return check


def _md_header(job_id: int) -> str:
    return (
        f"Carta de la oferta #{job_id}. Edita el texto (saludo, párrafos y despedida "
        f"separados por líneas en blanco) y ejecuta: jobhunter letter export {job_id}"
    )


def _problems_comment(report: ValidationReport) -> str:
    lines = ["PROBLEMAS (las frases marcadas ⟦…⟧ no pasan la validación):"]
    for v in report.errors:
        lines.append(f"- [{v.rule}] {v.reason}")
    return "\n".join(lines).replace("--", "—")
