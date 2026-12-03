"""Flujos compuestos para la interfaz: «Buscar ahora» = recolectar → analizar → puntuar.

Equivale a `jobs fetch` + `jobs analyze` + `jobs rank`. Un fallo del LLM (Ollama caído) no
impide recolectar ni puntuar: se anota y se puntúa por reglas, como en la CLI.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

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
) -> SearchReport:
    rep = SearchReport()
    if app_cfg.mail_alerts.enabled and not only:  # una fuente suelta no relee el correo
        # Un fallo del buzón (credenciales, red) no impide el resto de la búsqueda.
        from jobhunter.services.mail_alerts import MailAlertsError, import_alerts

        if progress:
            progress("Leyendo alertas del correo…")
        try:
            rep.mail_new = import_alerts(sf, app_cfg).new
        except MailAlertsError as exc:
            rep.notes.append(f"Alertas de correo: {exc}")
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
    ranked = rerank(sf, app_cfg, embedder=embedder, progress=progress)
    rep.scored = ranked.scored
    if ranked.embed_note:
        rep.notes.append(ranked.embed_note)
    log.info("search now done", new=rep.new, analyzed=rep.analyzed, scored=rep.scored)
    return rep
