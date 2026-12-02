"""Análisis de ofertas con el LLM local → `JobRequirements` guardado en `jobs.requirements`.

Solo se analizan las ofertas que pasan el filtro duro (`match.hard_filter`), ordenadas por
una puntuación previa sin LLM (`match.score_job` con `req=None`) y hasta
`matching.top_n_for_llm_analysis`. Dos niveles de caché:
- `jobs.analysis_meta` (modelo + versión del prompt + hash del contenido): si coinciden,
  la oferta no se vuelve a enviar;
- `llm_cache`: misma petición exacta → misma respuesta sin llamar a Ollama.
Cada oferta se guarda al terminar (reanudable); un error en una oferta no para el resto,
salvo que Ollama no esté disponible.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.db.base import utcnow
from jobhunter.db.models import Job, UserFeedback
from jobhunter.llm.base import LLMClient
from jobhunter.llm.errors import (
    LLMError,
    LLMNotConfiguredError,
    ModelNotFoundError,
    OllamaUnavailableError,
)
from jobhunter.log import get_logger
from jobhunter.pipeline.match import JobView, MatchContext, hard_filter, rank_key, score_job
from jobhunter.pipeline.requirements import (
    TASK,
    JobRequirements,
    build_extract_messages,
)

log = get_logger("analyze")

# Errores que afectan a todas las ofertas: no tiene sentido seguir.
FATAL_ERRORS = (OllamaUnavailableError, ModelNotFoundError, LLMNotConfiguredError)


def prompt_version() -> str:
    return build_extract_messages("x")[2]


def llm_job_text(job: Job, max_chars: int) -> str:
    """Texto que se envía al LLM: cabecera con los datos de la fuente + descripción."""
    head = [job.title, f"Empresa: {job.company}"]
    if job.location:
        head.append(f"Ubicación: {job.location}")
    desc = (job.description_text or "").strip()
    if len(desc) > max_chars:
        desc = desc[:max_chars] + "\n[…]"
    return "\n".join(head) + "\n\n" + desc


def load_requirements(job: Job) -> JobRequirements | None:
    """Requisitos guardados, o None si no hay o el esquema ha cambiado."""
    if not job.requirements:
        return None
    try:
        return JobRequirements.model_validate(job.requirements)
    except ValidationError:
        return None


def is_fresh(job: Job, model: str, version: str) -> bool:
    meta = job.analysis_meta or {}
    return (
        job.requirements is not None
        and meta.get("model") == model
        and meta.get("prompt_version") == version
        and meta.get("content_hash") == (job.content_hash or "")
        and load_requirements(job) is not None
    )


def base_query():  # noqa: ANN201
    """Activas, relevantes, sin duplicados y sin 👎 (el resto del filtro duro va en Python)."""
    return select(Job).where(
        Job.is_active.is_(True),
        Job.is_relevant.is_(True),
        Job.duplicate_of_id.is_(None),
        or_(Job.user_feedback.is_(None), Job.user_feedback != UserFeedback.DISLIKE),
    )


@dataclass
class AnalyzeReport:
    candidates: int = 0  # pasan el filtro duro (sin LLM)
    fresh: int = 0  # ya analizadas con este modelo/prompt/contenido
    selected: int = 0
    analyzed: int = 0
    from_cache: int = 0
    excluded_after: int = 0  # descartadas por el filtro duro con los datos del LLM
    errors: list[dict[str, Any]] = field(default_factory=list)
    remaining: int = 0  # candidatas sin analizar que no entraron en el top N
    model: str = ""
    prompt_version: str = ""


def select_jobs(
    s: Session,
    ctx: MatchContext,
    *,
    model: str,
    version: str,
    limit: int,
    since: datetime | None = None,
    job_ids: list[int] | None = None,
    force: bool = False,
) -> tuple[list[Job], AnalyzeReport]:
    rep = AnalyzeReport(model=model, prompt_version=version)
    if job_ids:
        # Petición explícita: se analizan aunque no pasen el filtro duro.
        jobs = list(s.scalars(select(Job).where(Job.id.in_(job_ids)).order_by(Job.id)))
        rep.candidates = len(jobs)
        todo = [j for j in jobs if force or not is_fresh(j, model, version)]
        rep.fresh = len(jobs) - len(todo)
        rep.selected = len(todo)
        return todo, rep

    q = base_query()
    if since is not None:
        q = q.where(Job.first_seen_at >= since)
    scored = []
    for job in s.scalars(q):
        view = JobView.from_job(job)
        if hard_filter(ctx, view, None):
            continue
        rep.candidates += 1
        if not force and is_fresh(job, model, version):
            rep.fresh += 1
            continue
        scored.append((score_job(ctx, view), job))
    scored.sort(key=lambda t: rank_key(t[0]))
    chosen = [job for _, job in scored[:limit]]
    rep.selected = len(chosen)
    rep.remaining = max(0, len(scored) - limit)
    return chosen, rep


def analyze_jobs(
    sf: sessionmaker[Session],
    client: LLMClient,
    ctx: MatchContext,
    *,
    limit: int | None = None,
    since: datetime | None = None,
    job_ids: list[int] | None = None,
    force: bool = False,
    progress: Callable[[int, int, Job], None] | None = None,
) -> AnalyzeReport:
    model = getattr(client, "model", "") or ""
    version = prompt_version()
    max_chars = ctx.matching.analysis_max_chars
    n = limit or ctx.matching.top_n_for_llm_analysis
    with sf() as s:
        jobs, rep = select_jobs(
            s, ctx, model=model, version=version, limit=n, since=since, job_ids=job_ids,
            force=force,
        )  # fmt: skip
        # Los hilos solo hacen la llamada al LLM (con datos simples); la sesión de BD y los
        # objetos ORM se tocan únicamente desde este hilo.
        prompts = {j.id: build_extract_messages(llm_job_text(j, max_chars))[:2] for j in jobs}

        def call(job_id: int) -> tuple[JobRequirements | None, bool, Exception | None]:
            system, user = prompts[job_id]
            try:
                req = client.generate_structured(JobRequirements, system, user, task=TASK)
            except Exception as exc:  # noqa: BLE001  (se reparte en el hilo principal)
                return None, False, exc
            metrics = client.last_metrics
            return req, bool(metrics and metrics.cached), None

        workers = max(1, min(ctx.matching.analysis_workers, len(jobs) or 1))
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="analyze")
        futures = [pool.submit(call, j.id) for j in jobs]
        for i, (job, fut) in enumerate(zip(jobs, futures, strict=True), 1):
            if progress:
                progress(i, len(jobs), job)
            req, cached, err = fut.result()
            if isinstance(err, FATAL_ERRORS):
                pool.shutdown(wait=False, cancel_futures=True)
                s.commit()
                raise err
            if err is not None:
                if not isinstance(err, LLMError):
                    pool.shutdown(wait=False, cancel_futures=True)
                    s.commit()
                    raise err
                rep.errors.append({"job_id": job.id, "error": str(err)})
                log.warning("analyze failed", job_id=job.id, error=type(err).__name__)
                continue
            assert req is not None
            job.requirements = req.model_dump(mode="json")
            job.analysis_meta = {
                "model": model,
                "prompt_version": version,
                "content_hash": job.content_hash or "",
                "from_cache": cached,
            }
            job.analyzed_at = utcnow()
            rep.analyzed += 1
            rep.from_cache += cached
            if hard_filter(ctx, JobView.from_job(job), req):
                rep.excluded_after += 1
            s.commit()
        pool.shutdown()
    log.info(
        "analyze done", candidates=rep.candidates, fresh=rep.fresh, selected=rep.selected,
        analyzed=rep.analyzed, from_cache=rep.from_cache, errors=len(rep.errors),
    )  # fmt: skip
    return rep
