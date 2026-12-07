"""Flujos compuestos para la interfaz y la CLI.

- «Buscar ahora» (`search_now`, `jobs search`) = correo → recolectar → analizar → puntuar.
- «Analizar pendientes» (`process_pending`, `jobs pending`) = correo → analizar todas las ofertas
  sin analizar (sin el tope de `top_n_for_llm_analysis`) → puntuar.

Un fallo del LLM (Ollama caído) o del buzón no impide el resto: se anota y se puntúa por
reglas, como en la CLI. Antes de puntuar se reentrenan los pesos si hay valoraciones nuevas.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import AppConfig
from jobhunter.llm.base import LLMClient
from jobhunter.llm.cache import LLMCache
from jobhunter.llm.errors import LLMError
from jobhunter.log import get_logger
from jobhunter.pipeline.analyze import analyze_jobs
from jobhunter.pipeline.collect import SourceRunResult
from jobhunter.services.jobs import (
    CompleteResult,
    complete_description,
    enabled_fetch_sources,
    fetch_jobs,
    housekeeping,
)
from jobhunter.services.learning import (
    LearningError,
    load_learned_weights,
    rating_counts,
    train_weights,
)
from jobhunter.services.ranking import (
    RankingError,
    RankReport,
    build_match_context,
    load_profile_data,
    rank_jobs,
)

log = get_logger("workflow")

Progress = Callable[[str], None]
PENDING_LIMIT = 5000  # «Analizar pendientes»: todas, sin el tope por ejecución


def _import_mail(sf: sessionmaker[Session], app_cfg: AppConfig, notes: list[str],
                 progress: Progress | None) -> int:  # fmt: skip
    """Nuevas ofertas del correo; un fallo del buzón (credenciales, red) solo se anota."""
    if not app_cfg.mail_alerts.enabled:
        return 0
    from jobhunter.services.mail_alerts import MailAlertsError, import_alerts

    if progress:
        progress("Leyendo alertas del correo…")
    try:
        return import_alerts(sf, app_cfg).new
    except MailAlertsError as exc:
        notes.append(f"Alertas de correo: {exc}")
        return 0


def maybe_retrain(
    sf: sessionmaker[Session], app_cfg: AppConfig, data_dir: Path | None
) -> str | None:
    """Reentrena los pesos del ranking si hay valoraciones nuevas desde el último entrenamiento.

    Solo con `data_dir` explícito (los tests no escriben en el data/ real). Devuelve una nota.
    """
    if data_dir is None or not app_cfg.matching.use_learned_weights:
        return None
    likes, dislikes = rating_counts(sf)
    lw = load_learned_weights(data_dir)
    if lw is not None and (lw.likes, lw.dislikes) == (likes, dislikes):
        return None
    try:
        lw = train_weights(sf, app_cfg, data_dir=data_dir)
    except LearningError:
        return None  # aún pocas valoraciones o sin señal clara: siguen los pesos actuales
    return f"Pesos del ranking reentrenados con {lw.n} valoraciones"


@dataclass
class SearchReport:
    runs: list[SourceRunResult] = field(default_factory=list)
    analyzed: int = 0
    scored: int = 0
    mail_new: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def new(self) -> int:
        return sum(int(r.stats.get("new", 0)) for r in self.runs)

    @property
    def failed(self) -> list[str]:
        return [r.source for r in self.runs if r.status == "failed"]


def rerank(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    *,
    embedder: LLMClient | None,
    progress: Progress | None = None,
) -> RankReport:
    data = load_profile_data()
    ctx = build_match_context(app_cfg, data)
    if progress:
        progress("Puntuando ofertas…")
    return rank_jobs(sf, ctx, cv=data.cv, embedder=embedder,
                     embed_model=app_cfg.llm.embedding_model, cache=LLMCache(sf))  # fmt: skip


@dataclass
class CompletionReport:
    result: CompleteResult
    analyzed: bool = False
    notes: list[str] = field(default_factory=list)


def complete_and_analyze(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    job_id: int,
    text: str,
    *,
    llm: LLMClient | None,
    embedder: LLMClient | None = None,
    force: bool = False,
    progress: Progress | None = None,
) -> CompletionReport:
    """Guarda la descripción completa, reanaliza esa oferta y vuelve a puntuar."""
    if progress:
        progress("Guardando la descripción completa…")
    rep = CompletionReport(complete_description(sf, app_cfg, job_id, text, force=force))
    try:
        if llm is not None:
            if progress:
                progress("Analizando la oferta completa…")
            ctx = build_match_context(app_cfg, load_profile_data())
            try:
                a = analyze_jobs(sf, llm, ctx, job_ids=[job_id])
                rep.analyzed = bool(a.analyzed)
                rep.notes += [e["error"] for e in a.errors]
            except LLMError as exc:
                rep.notes.append(f"Sin análisis LLM ({exc}); se puntúa por reglas.")
                embedder = None
        rerank(sf, app_cfg, embedder=embedder, progress=progress)
    except RankingError as exc:  # la descripción ya está guardada
        rep.notes.append(str(exc))
    return rep


def search_now(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    *,
    llm: LLMClient | None,
    embedder: LLMClient | None = None,
    only: list[str] | None = None,
    progress: Progress | None = None,
    data_dir: Path | None = None,
) -> SearchReport:
    rep = SearchReport()
    if not only:  # una fuente suelta no relee el correo
        rep.mail_new = _import_mail(sf, app_cfg, rep.notes, progress)
    names = only or enabled_fetch_sources(app_cfg)
    rep.runs = fetch_jobs(sf, app_cfg, only=names, progress=progress)
    data = load_profile_data()
    ctx = build_match_context(app_cfg, data)
    if llm is not None:
        try:
            a = analyze_jobs(
                sf, llm, ctx,
                progress=(lambda i, n, j: progress(f"Analizando {i}/{n}: {j.title[:60]}"))
                if progress else None,
            )  # fmt: skip
            rep.analyzed = a.analyzed
            rep.notes += [f"#{e['job_id']}: {e['error']}" for e in a.errors]
        except LLMError as exc:
            rep.notes.append(f"Sin análisis LLM ({exc}); se puntúa por reglas.")
            embedder = None
    _finish(sf, app_cfg, rep, embedder=embedder, progress=progress, data_dir=data_dir)
    log.info("search now done", new=rep.new, analyzed=rep.analyzed, scored=rep.scored)
    return rep


def _finish(sf: sessionmaker[Session], app_cfg: AppConfig, rep: SearchReport, *,
            embedder: LLMClient | None, progress: Progress | None,
            data_dir: Path | None) -> None:  # fmt: skip
    """Reentrena (si toca) y puntúa."""
    if note := maybe_retrain(sf, app_cfg, data_dir):
        rep.notes.append(note)
    ranked = rerank(sf, app_cfg, embedder=embedder, progress=progress)
    rep.scored = ranked.scored
    if ranked.embed_note:
        rep.notes.append(ranked.embed_note)


def process_pending(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    *,
    llm: LLMClient | None,
    embedder: LLMClient | None = None,
    progress: Progress | None = None,
    data_dir: Path | None = None,
) -> SearchReport:
    """«Analizar pendientes»: importa el correo, analiza todas las ofertas sin analizar que
    pasan el filtro duro (no solo las `top_n_for_llm_analysis` de cada búsqueda) y puntúa."""
    rep = SearchReport()
    housekeeping(sf, app_cfg)
    rep.mail_new = _import_mail(sf, app_cfg, rep.notes, progress)
    if llm is None:
        rep.notes.append("Sin LLM configurado: se puntúa por reglas.")
    else:
        ctx = build_match_context(app_cfg, load_profile_data())
        try:
            a = analyze_jobs(
                sf, llm, ctx, limit=PENDING_LIMIT,
                progress=(lambda i, n, j: progress(f"Analizando {i}/{n}: {j.title[:60]}"))
                if progress else None,
            )  # fmt: skip
            rep.analyzed = a.analyzed
            rep.notes += [f"#{e['job_id']}: {e['error']}" for e in a.errors]
        except LLMError as exc:
            rep.notes.append(f"Sin análisis LLM ({exc}); se puntúa por reglas.")
            embedder = None
    _finish(sf, app_cfg, rep, embedder=embedder, progress=progress, data_dir=data_dir)
    log.info("pending processed", mail_new=rep.mail_new, analyzed=rep.analyzed,
             scored=rep.scored)  # fmt: skip
    return rep
