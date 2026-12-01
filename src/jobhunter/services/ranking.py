"""Servicios de análisis, ranking y feedback (compartidos por la CLI y la web)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import (
    AppConfig,
    ConfigError,
    MatchingConfig,
    ProfileConfig,
    get_paths,
    load_profile,
)
from jobhunter.cv.aliases import get_aliases
from jobhunter.cv.facts import build_facts
from jobhunter.cv.schema import CVError, MasterCV, load_master_cv
from jobhunter.db.base import utcnow
from jobhunter.db.models import Job, UserFeedback
from jobhunter.llm.base import LLMClient
from jobhunter.llm.cache import LLMCache
from jobhunter.llm.errors import LLMError
from jobhunter.log import get_logger
from jobhunter.pipeline.analyze import load_requirements
from jobhunter.pipeline.embeddings import (
    cv_chunks,
    embed_cv,
    ensure_job_embeddings,
    similarity,
)
from jobhunter.pipeline.match import JobView, MatchContext, MatchResult, build_context, rank_key
from jobhunter.pipeline.match import score_job as _score_job

log = get_logger("ranking")


class RankingError(Exception):
    """Falta algo para puntuar (CV maestro/facts); mensaje con la acción a seguir."""


@dataclass
class ProfileData:
    profile: ProfileConfig
    facts: dict[str, Any]
    cv: MasterCV | None


def load_profile_data(data_dir: Path | None = None) -> ProfileData:
    """Perfil + facts (data/facts.json o, si falta, derivados del CV maestro)."""
    data_dir = data_dir or get_paths().data_dir
    try:
        profile = load_profile()
    except ConfigError:
        profile = ProfileConfig()
    master = data_dir / "master_cv.yaml"
    cv = None
    if master.is_file():
        try:
            cv = load_master_cv(master)
        except CVError as exc:
            raise RankingError(f"El CV maestro no es válido ({exc}). Ejecuta: jobhunter cv "
                               "validate") from None  # fmt: skip
    facts_path = data_dir / "facts.json"
    if facts_path.is_file():
        facts = json.loads(facts_path.read_text(encoding="utf-8"))
    elif cv is not None:
        facts = build_facts(cv, get_aliases())
    else:
        raise RankingError(
            "Falta el CV maestro (data/master_cv.yaml). Ejecuta: jobhunter cv import y "
            "jobhunter cv facts"
        )
    return ProfileData(profile, facts, cv)


def _learned_matching(matching: MatchingConfig) -> MatchingConfig:
    from jobhunter.services.learning import apply_learned

    return apply_learned(matching)


def build_match_context(app_cfg: AppConfig, data: ProfileData) -> MatchContext:
    """Contexto de puntuación; usa los pesos aprendidos de mi feedback si existen."""
    return build_context(
        data.profile.search, _learned_matching(app_cfg.matching), get_aliases(), data.facts,
        data.profile.candidate,
    )


# --------------------------------------------------------------------------- ranking


@dataclass
class RankedRow:
    job_id: int
    score: float
    title: str
    company: str
    short: str
    analyzed: bool
    feedback: str | None


@dataclass
class RankReport:
    rows: list[RankedRow] = field(default_factory=list)
    scored: int = 0
    excluded: int = 0
    hidden_disliked: int = 0
    embed_note: str | None = None
    unanalyzed: int = 0  # puntuadas sin análisis LLM


def score_one(ctx: MatchContext, job: Job, sim: float | None = None) -> MatchResult:
    return _score_job(ctx, JobView.from_job(job), load_requirements(job), sim)


def rank_jobs(
    sf: sessionmaker[Session],
    ctx: MatchContext,
    *,
    cv: MasterCV | None,
    embedder: LLMClient | None = None,
    embed_model: str = "",
    cache: LLMCache | None = None,
    top: int = 20,
    include_disliked: bool = False,
    now: Callable[[], datetime] = utcnow,
) -> RankReport:
    """Puntúa todas las ofertas candidatas, guarda score/score_breakdown y devuelve el top."""
    rep = RankReport()
    weights = ctx.matching.weights.model_dump()
    with sf() as s:
        q = select(Job).where(
            or_(
                (Job.is_active.is_(True)
                 & Job.is_relevant.is_(True)
                 & Job.duplicate_of_id.is_(None)),
                Job.score.is_not(None),  # puntuadas antes: hay que refrescarlas o limpiarlas
            )
        ).order_by(Job.id)  # fmt: skip
        jobs = list(s.scalars(q))
        views = {j.id: (JobView.from_job(j), load_requirements(j)) for j in jobs}
        pre = {j.id: _score_job(ctx, *views[j.id]) for j in jobs}
        passing = [j for j in jobs if pre[j.id].passed]

        sims: dict[int, float] = {}
        if embedder is not None and passing:
            if cv is None:
                rep.embed_note = "Sin CV maestro: no se calcula la similitud por embeddings."
            else:
                try:
                    cv_vecs = embed_cv(embedder, embed_model, cv_chunks(cv), cache)
                    vecs = ensure_job_embeddings(
                        s, embedder, embed_model, passing, ctx.matching.embedding_max_chars
                    )
                    sims = {jid: similarity(v, cv_vecs) for jid, v in vecs.items()}
                except LLMError as exc:
                    rep.embed_note = f"Embeddings no disponibles ({exc}); se puntúa sin ellos."
                    log.warning("embeddings unavailable", error=type(exc).__name__)
        elif embedder is None:
            rep.embed_note = "Embeddings desactivados (--no-embed)."

        stamp = now()
        results: list[tuple[MatchResult, Job]] = []
        for j in jobs:
            res = _score_job(ctx, *views[j.id], sims.get(j.id)) if pre[j.id].passed else pre[j.id]
            j.score = res.score
            j.score_breakdown = res.breakdown(weights)
            j.scored_at = stamp
            if res.passed:
                rep.scored += 1
                rep.unanalyzed += not res.analyzed
                results.append((res, j))
            else:
                rep.excluded += 1
        s.commit()

        results.sort(key=lambda t: rank_key(t[0]))
        for res, j in results:
            fb = j.user_feedback.value if j.user_feedback else None
            if fb == UserFeedback.DISLIKE.value and not include_disliked:
                rep.hidden_disliked += 1
                continue
            if len(rep.rows) < top:
                rep.rows.append(RankedRow(j.id, res.score or 0.0, j.title, j.company, res.short,
                                          res.analyzed, fb))  # fmt: skip
    return rep


# --------------------------------------------------------------------------- feedback


def rate_job(sf: sessionmaker[Session], job_id: int, value: str) -> Job:
    """like | dislike | clear. Se guarda para ajustar pesos más adelante (sin aprendizaje aún)."""
    if value not in ("like", "dislike", "clear"):
        raise ValueError("valor de feedback: like, dislike o clear")
    with sf() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise KeyError(job_id)
        job.user_feedback = None if value == "clear" else UserFeedback(value)
        job.feedback_at = utcnow()
        s.commit()
        s.refresh(job)
        s.expunge(job)
        return job
