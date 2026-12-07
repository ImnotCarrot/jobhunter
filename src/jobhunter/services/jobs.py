"""Servicios de ofertas compartidos por la CLI y la web: recolectar, listar, ver."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from jobhunter.config import AppConfig, ConfigError, Search, load_profile
from jobhunter.db.base import utcnow
from jobhunter.db.models import Job, Run, Seniority
from jobhunter.pipeline.collect import Collector, SourceRunResult
from jobhunter.pipeline.complete import extract_full_description
from jobhunter.sources.companies import load_companies
from jobhunter.sources.http import build_http_client
from jobhunter.sources.registry import KNOWN_SOURCES, NON_FETCH_SOURCES, build_sources, source_note


def load_search() -> Search:
    """Preferencias de búsqueda; si profile.yaml falta o no es válido, valores por defecto."""
    try:
        return load_profile().search
    except ConfigError:
        return Search()


def enabled_fetch_sources(app_cfg: AppConfig) -> list[str]:
    return [s for s in app_cfg.collection.enabled_sources if s not in NON_FETCH_SOURCES]


def housekeeping(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    *,
    collector: Collector | None = None,
    also_keep: list[str] | None = None,
) -> dict[str, int]:
    """Cierra ejecuciones colgadas e inactiva las ofertas de fuentes desactivadas.

    Barato e idempotente: se llama antes de cada recolección y al abrir la app.
    """
    collector = collector or Collector(sf, app_cfg, load_search())
    keep = {*app_cfg.collection.enabled_sources, *NON_FETCH_SOURCES, *(also_keep or [])}
    off = collector.deactivate_disabled_sources(keep)
    return {"stale_runs": collector.close_stale_runs(), "deactivated": sum(off.values())}


def fetch_jobs(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    only: list[str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> list[SourceRunResult]:
    names = only or enabled_fetch_sources(app_cfg)
    sources = build_sources(names, load_companies())
    collector = Collector(sf, app_cfg, load_search())
    housekeeping(sf, app_cfg, collector=collector, also_keep=names)
    with build_http_client(app_cfg.collection, sf) as http:
        if progress is None:
            return collector.run(sources, http)
        results: list[SourceRunResult] = []
        for i, src in enumerate(sources, 1):
            progress(f"Fuente {i}/{len(sources)}: {src.name}…")
            results.extend(collector.run([src], http))
        return results


@dataclass
class ManualAddResult:
    job_id: int
    kind: str  # new | duplicate | updated | unchanged
    title: str
    company: str
    seniority: str
    seniority_reason: str
    relevance_reason: str

    @property
    def verb(self) -> str:
        return {"new": "Añadida", "duplicate": "Añadida (duplicada)", "updated": "Actualizada",
                "unchanged": "Ya existía"}[self.kind]  # fmt: skip


def add_manual_job(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    *,
    url: str | None = None,
    text: str | None = None,
    title: str | None = None,
    company: str | None = None,
) -> ManualAddResult:
    """Oferta a mano (fuente Manual) por el mismo pipeline que el resto.

    Lanza `ManualNeedsText` si la URL no se puede descargar (dominio vetado o robots.txt) y
    `SourceError` si falla la descarga.
    """
    from jobhunter.sources.manual import from_text, from_url

    if not url and not (text or "").strip():
        raise ValueError("Indica una URL o pega el texto de la oferta.")
    if text and text.strip():
        raw = from_text(text, url=url or None, title=title or None, company=company or None)
    else:
        with build_http_client(app_cfg.collection) as http:
            raw = from_url(http, url, title=title or None, company=company or None)
    out = Collector(sf, app_cfg, load_search()).add_manual(raw)
    j = out.job
    return ManualAddResult(j.id, out.kind, j.title, j.company, j.seniority.value,
                           j.seniority_reason or "", j.relevance_reason or "")  # fmt: skip


@dataclass
class CompleteResult:
    job_id: int
    title: str
    chars_before: int
    chars_after: int
    seniority: str
    relevant: bool
    relevance_reason: str


def complete_description(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    job_id: int,
    text: str,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> CompleteResult:
    """Completa la descripción recortada de una oferta con el texto copiado por mí.

    Lanza `CompletionError` si el texto no es de esa oferta (salvo `force`) o no aporta nada.
    `dry_run` solo comprueba el texto.
    """
    with sf() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise ValueError(f"No existe la oferta #{job_id}.")
        before = job.description_text or ""
        meta = job.source_meta or {}
        # El resumen de una alerta de correo lo escribimos nosotros: no está en la página, así
        # que la oferta se reconoce por el puesto.
        email_stub = meta.get("via") == "email-alert" and not meta.get("completed_description")
        full = extract_full_description(text, "" if email_stub else before, job.title,
                                        force=force)  # fmt: skip
        if not dry_run:
            Collector(sf, app_cfg, load_search()).complete_description(s, job, full)
        res = CompleteResult(job.id, job.title, len(before), len(full), job.seniority.value,
                             bool(job.is_relevant), job.relevance_reason or "")  # fmt: skip
        if not dry_run:
            s.commit()
        return res


_SINCE = re.compile(r"^\s*(\d+)\s*([mhdw])\s*$", re.I)


def parse_since(value: str) -> timedelta:
    m = _SINCE.match(value or "")
    if not m:
        raise ValueError("formato de --since: número + m/h/d/w (p. ej. 24h, 7d)")
    n, unit = int(m.group(1)), m.group(2).lower()
    return {"m": timedelta(minutes=n), "h": timedelta(hours=n),
            "d": timedelta(days=n), "w": timedelta(weeks=n)}[unit]  # fmt: skip


@dataclass
class JobFilters:
    new_since: datetime | None = None
    seniority: list[Seniority] | None = None
    sources: list[str] | None = None
    include_irrelevant: bool = False
    include_inactive: bool = False
    include_duplicates: bool = False
    limit: int = 50


def jobs_query(f: JobFilters) -> Select:
    q = select(Job)
    if not f.include_inactive:
        q = q.where(Job.is_active.is_(True))
    if not f.include_irrelevant:
        q = q.where(Job.is_relevant.is_(True))
    if not f.include_duplicates:
        q = q.where(Job.duplicate_of_id.is_(None))
    if f.new_since is not None:
        q = q.where(Job.first_seen_at >= f.new_since)
    if f.seniority:
        q = q.where(Job.seniority.in_(f.seniority))
    elif not f.include_irrelevant:  # piden demasiada experiencia: fuera del listado
        q = q.where(Job.seniority != Seniority.SENIOR)
    if f.sources:
        q = q.where(Job.source.in_(f.sources))
    return q.order_by(Job.first_seen_at.desc(), Job.posted_at.desc(), Job.id.desc()).limit(
        f.limit
    )


def list_jobs(s: Session, f: JobFilters) -> list[Job]:
    return list(s.scalars(jobs_query(f)))


def duplicates_of(s: Session, job_id: int) -> list[Job]:
    return list(s.scalars(select(Job).where(Job.duplicate_of_id == job_id)))


def list_runs(s: Session, limit: int = 20) -> list[Run]:
    return list(s.scalars(select(Run).order_by(Run.id.desc()).limit(limit)))


def source_summary(s: Session) -> dict[str, dict[str, object]]:
    """Por fuente: ofertas activas y última ejecución."""
    out: dict[str, dict[str, object]] = {}
    for src, n in s.execute(
        select(Job.source, func.count()).where(Job.is_active.is_(True)).group_by(Job.source)
    ):
        out.setdefault(src, {})["active"] = n
    r2 = aliased(Run)
    latest = select(func.max(r2.id)).group_by(r2.source)
    for run in s.scalars(select(Run).where(Run.id.in_(latest))):
        out.setdefault(run.source, {})["last_run"] = run
    return out


def new_since(since: str | None) -> datetime:
    """`--new` sin `--since` = últimas 24 h."""
    return utcnow() - parse_since(since or "24h")


# --------------------------------------------------------------------------- vistas para la UI


@dataclass(frozen=True)
class RunRow:
    id: int
    source: str
    started_at: datetime | None
    finished_at: datetime | None
    status: str
    fetched: int
    new: int
    updated: int
    errors: list[str]

    @classmethod
    def from_run(cls, r: Run) -> RunRow:
        errs = []
        for e in r.errors or []:
            if isinstance(e, dict):
                scope = f"[{e['scope']}] " if e.get("scope") else ""
                errs.append(f"{scope}{e.get('error', e)}")
            else:
                errs.append(str(e))
        return cls(r.id, r.source, _utc(r.started_at), _utc(r.finished_at), r.status or "?",
                   r.fetched or 0, r.new or 0, r.updated or 0, errs)  # fmt: skip


@dataclass(frozen=True)
class SourceRow:
    name: str
    enabled: bool
    active_jobs: int
    last_run: RunRow | None
    note: str = ""  # p. ej. «falta clave: ADZUNA_APP_ID»


def _utc(dt: datetime | None) -> datetime | None:
    from datetime import UTC

    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _env_values() -> dict[str, str | None]:
    """`.env` del proyecto + variables de entorno (solo para saber si hay clave, sin leerla)."""
    import os

    from dotenv import dotenv_values

    from jobhunter.config import get_paths

    return {**dotenv_values(get_paths().root / ".env"), **os.environ}


def runs_overview(sf: sessionmaker[Session], limit: int = 50) -> list[RunRow]:
    with sf() as s:
        return [RunRow.from_run(r) for r in list_runs(s, limit)]


def filter_sources(app_cfg: AppConfig, env: Mapping[str, str | None] | None = None) -> list[str]:
    """Fuentes del filtro de la bandeja: las activadas en app.yaml que funcionan (registradas,
    verificadas y con sus claves). Una fuente nueva aparece en cuanto se activa; una
    desactivada desaparece aunque queden ofertas suyas."""
    env = _env_values() if env is None else env
    return sorted(
        n for n in dict.fromkeys(app_cfg.collection.enabled_sources)
        if n in KNOWN_SOURCES and not source_note(n, env)
    )


def sources_overview(sf: sessionmaker[Session], app_cfg: AppConfig) -> list[SourceRow]:
    """Todas las fuentes conocidas (activadas o no) más las que tienen datos."""
    enabled = set(app_cfg.collection.enabled_sources)
    env = _env_values()
    with sf() as s:
        summary = source_summary(s)
        names = sorted(enabled | set(summary) | KNOWN_SOURCES)
        return [
            SourceRow(
                n, n in enabled, int(summary.get(n, {}).get("active", 0)),  # type: ignore[arg-type]
                RunRow.from_run(summary[n]["last_run"])  # type: ignore[arg-type]
                if "last_run" in summary.get(n, {}) else None,
                source_note(n, env),
            )  # fmt: skip
            for n in names
        ]
