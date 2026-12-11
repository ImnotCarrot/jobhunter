"""Servicio de recolección: fuentes → normalize → dedup → junior_filter → relevancia → BD.

Lo usan la CLI y (más adelante) la web. Idempotente: repetirlo no crea duplicados.
Cada fuente tiene su fila en `runs`; un fallo de una fuente (o de una empresa) se
registra y no detiene las demás.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import AppConfig, Search
from jobhunter.db.base import utcnow
from jobhunter.db.models import Job, RemoteType, Run
from jobhunter.log import get_logger
from jobhunter.pipeline.dedup import (
    Candidate,
    canonical_url,
    dedup_key,
    find_fuzzy_duplicate,
    norm_company,
)
from jobhunter.pipeline.junior_filter import classify
from jobhunter.pipeline.normalize import (
    NormalizedJob,
    clean_text,
    content_hash,
    from_stored,
    has_tracking_key,
    normalize,
)
from jobhunter.pipeline.relevance import assess
from jobhunter.sources.base import (
    FetchContext,
    JobSource,
    RawJob,
    ScopeResult,
    describe_error,
)
from jobhunter.sources.http import HttpClient

log = get_logger("collect")

MAX_ERRORS_PER_RUN = 50
STALE_RUN_AFTER = timedelta(hours=3)  # la recolección más lenta (Workday) tarda minutos
INTERRUPTED = "Interrumpida: la app o el proceso se cerró antes de terminar."


def aware(dt: datetime | None) -> datetime | None:
    """SQLite devuelve datetimes sin zona: todo se guarda en UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@dataclass
class SourceRunResult:
    source: str
    run_id: int | None
    status: str
    stats: dict[str, int] = field(default_factory=dict)
    errors: list[dict[str, Any]] = field(default_factory=list)
    note: str | None = None


@dataclass
class UpsertOutcome:
    job: Job
    kind: str  # new | duplicate | updated | unchanged
    reactivated: bool = False


def _meta(n: NormalizedJob) -> dict[str, Any] | None:
    meta = {k: v for k, v in n.extra.items() if v not in (None, "", [], {})}
    if n.country_code:
        meta["country_code"] = n.country_code
    return meta or None


class DuplicateIndex:
    """Ofertas activas y no duplicadas, agrupadas por empresa normalizada (para fuzzy)."""

    def __init__(self, session: Session) -> None:
        self.by_company: dict[str, list[Candidate]] = {}
        rows = session.execute(
            select(Job.id, Job.source, Job.company, Job.title, Job.description_text).where(
                Job.is_active.is_(True), Job.duplicate_of_id.is_(None)
            )
        )
        for r in rows:
            self.add(Candidate(r.id, r.source, r.company, r.title, r.description_text or ""))

    def add(self, c: Candidate) -> None:
        self.by_company.setdefault(norm_company(c.company), []).append(c)

    def candidates(self, company: str) -> list[Candidate]:
        return self.by_company.get(norm_company(company), [])


@dataclass
class _Tally:
    """Recuento de una ejecución de una fuente."""

    stats: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, Any]] = field(default_factory=list)
    scopes_ok: int = 0
    scopes_err: int = 0


class Collector:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        app_cfg: AppConfig,
        search: Search | None = None,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self.sf = session_factory
        self.cfg = app_cfg.collection
        self.search = search or Search()
        self.now = now
        self._index: DuplicateIndex | None = None

    # ------------------------------------------------------------------ helpers
    def _index_for(self, session: Session) -> DuplicateIndex:
        if self._index is None:
            self._index = DuplicateIndex(session)
        return self._index

    def _classify(self, job: Job, n: NormalizedJob) -> None:
        sres = classify(
            n.title,
            n.description_text,
            max_years_required=self.search.max_years_required,
            extra_exclude_title=self.search.roles_exclude_title,
        )
        job.seniority = sres.seniority
        job.seniority_reason = sres.reason
        rel = assess(n, self.search)
        job.is_relevant = rel.relevant
        job.relevance_reason = rel.reason

    def _find_duplicate(
        self, s: Session, n: NormalizedJob, cu: str | None, dk: str
    ) -> tuple[int, str] | None:
        def root(j: Job) -> int:
            return j.duplicate_of_id or j.id

        base = select(Job).where(
            Job.is_active.is_(True),
            ~((Job.source == n.source) & (Job.external_id == n.external_id)),
        )
        if cu:
            j = s.scalars(base.where(Job.canonical_url == cu).limit(1)).first()
            if j:
                return root(j), f"misma URL que #{root(j)} ({j.source})"
        # Fuentes sin nombre de empresa (EURES: oficinas públicas): empresa/título/ubicación
        # no identifican la oferta; dos con el mismo título genérico son ofertas distintas.
        if n.extra.get("dedup") == "url_only":
            return None
        j = s.scalars(base.where(Job.dedup_key == dk).limit(1)).first()
        if j:
            return root(j), f"misma empresa/título/ubicación que #{root(j)} ({j.source})"
        hit = find_fuzzy_duplicate(
            n.source, n.company, n.title, n.description_text,
            self._index_for(s).candidates(n.company),
        )  # fmt: skip
        if hit:
            c, why = hit
            return c.id, f"igual que #{c.id} ({c.source}): {why}"
        return None

    # ------------------------------------------------------------------ upsert
    def upsert(self, s: Session, raw: RawJob) -> UpsertOutcome:
        now = self.now()
        n = normalize(raw)
        if not n.title or not n.url:
            raise ValueError("oferta sin título o sin URL")
        job = s.scalars(
            select(Job).where(Job.source == n.source, Job.external_id == n.external_id)
        ).first()
        remote = n.remote_type is RemoteType.REMOTE
        cu = canonical_url(n.url)
        dk = dedup_key(n.company, n.title, n.location, remote)

        if job is None:
            job = Job(source=n.source, external_id=n.external_id, first_seen_at=now)
            self._apply(job, n, cu, dk)
            job.last_seen_at = now
            job.is_active = True
            job.missing_runs = 0
            self._classify(job, n)
            dup = self._find_duplicate(s, n, cu, dk)
            if dup:
                job.duplicate_of_id = dup[0]
                log.debug("duplicate", source=n.source, external_id=n.external_id, why=dup[1])
            s.add(job)
            s.flush()
            if not dup:
                self._index_for(s).add(
                    Candidate(job.id, job.source, job.company, job.title, n.description_text)
                )
            return UpsertOutcome(job, "duplicate" if dup else "new")

        reactivated = not job.is_active
        # Una descripción que completé a mano no se pisa con el recorte de la fuente.
        if (job.source_meta or {}).get("completed_description") and (
            n.extra.get("truncated_description") or not n.description_text
        ):
            n.extra.pop("truncated_description", None)
            n.extra["completed_description"] = True
            n.description_text = job.description_text or ""
            n.description_html = None
            n.content_hash = content_hash(n.title, n.company, n.location, n.description_text)
        job.last_seen_at = now
        job.missing_runs = 0
        job.is_active = True
        # Algunas fuentes no siempre traen la descripción (SmartRecruiters sin detalle):
        # no se pierde la que ya teníamos.
        if not n.description_text and job.description_text:
            n.description_text = job.description_text
            n.description_html = job.description_html
            n.content_hash = content_hash(n.title, n.company, n.location, n.description_text)
        changed = n.content_hash != job.content_hash
        if changed:
            self._apply(job, n, cu, dk)
        else:
            job.source_meta = _meta(n)
        # Reclasificar siempre (barato): recoge cambios de reglas o del perfil.
        self._classify(job, n)
        return UpsertOutcome(job, "updated" if changed else "unchanged", reactivated)

    def complete_description(self, s: Session, job: Job, text: str) -> None:
        """Sustituye una descripción recortada por la completa y reclasifica la oferta."""
        meta = dict(job.source_meta or {})
        meta.pop("truncated_description", None)
        meta["completed_description"] = True
        job.source_meta = meta
        job.description_text = text
        job.description_html = None
        job.content_hash = content_hash(job.title, job.company, job.location, text)
        self._classify(job, from_stored(job))

    def reclassify_all(self) -> Counter[str]:
        """Recalcula seniority y relevancia de todas las ofertas con el perfil actual."""
        changes: Counter[str] = Counter()
        with self.sf() as s:
            for job in s.scalars(select(Job)):
                if has_tracking_key(job.description_text):
                    job.description_text = clean_text(job.description_text) or None
                    job.source_meta = {**(job.source_meta or {}), "whole_description": True}
                    text = job.description_text or ""
                    job.content_hash = content_hash(job.title, job.company, job.location, text)
                    changes["cleaned"] += 1
                before = (job.seniority, job.is_relevant)
                self._classify(job, from_stored(job))
                changes["total"] += 1
                if job.seniority != before[0]:
                    changes["seniority"] += 1
                if job.is_relevant != before[1]:
                    changes["relevance"] += 1
            s.commit()
        return changes

    @staticmethod
    def _apply(job: Job, n: NormalizedJob, cu: str | None, dk: str) -> None:
        job.url = n.url
        job.canonical_url = cu
        job.title = n.title[:500]
        job.company = (n.company or "?")[:255]
        job.location = n.location
        job.remote_type = n.remote_type
        job.description_text = n.description_text or None
        job.description_html = n.description_html
        job.posted_at = n.posted_at
        job.content_hash = n.content_hash
        job.dedup_key = dk
        job.scope = n.scope
        job.source_meta = _meta(n)

    # ------------------------------------------------------------------ desaparecidas
    def _deactivate(self, s: Session, jobs: Iterable[Job]) -> int:
        count = 0
        for j in jobs:
            j.is_active = False
            count += 1
            # Sus duplicados activos dejan de estar ocultos.
            s.execute(
                update(Job)
                .where(Job.duplicate_of_id == j.id, Job.is_active.is_(True))
                .values(duplicate_of_id=None)
            )
        return count

    def _mark_missing(self, s: Session, source: str, scope: str | None, seen: set[str]) -> int:
        q = select(Job).where(Job.source == source, Job.is_active.is_(True))
        q = q.where(Job.scope == scope) if scope is not None else q.where(Job.scope.is_(None))
        to_off = []
        for j in s.scalars(q):
            if j.external_id in seen:
                continue
            j.missing_runs = (j.missing_runs or 0) + 1
            if j.missing_runs >= self.cfg.deactivate_after_missing_runs:
                to_off.append(j)
        return self._deactivate(s, to_off)

    def _expire_stale(self, s: Session, source: str) -> int:
        limit = self.now() - timedelta(days=self.cfg.stale_after_days)
        q = select(Job).where(
            Job.source == source, Job.is_active.is_(True), Job.last_seen_at < limit
        )
        return self._deactivate(s, list(s.scalars(q)))

    # ------------------------------------------------------------------ limpieza
    def close_stale_runs(self, older_than: timedelta = STALE_RUN_AFTER) -> int:
        """Ejecuciones que nunca terminaron (se cerró la app o el proceso a mitad) → `failed`.

        Solo las que empezaron hace más de `older_than`: otra ejecución en marcha (la tarea
        programada con la app abierta) no se toca.
        """
        limit = self.now() - older_than
        with self.sf() as s:
            runs = list(s.scalars(select(Run).where(Run.status.is_(None),
                                                    Run.started_at < limit)))  # fmt: skip
            for run in runs:
                run.status = "failed"
                run.errors = [{"scope": None, "error": INTERRUPTED}]
            s.commit()
        if runs:
            log.info("stale runs closed", count=len(runs))
        return len(runs)

    def deactivate_disabled_sources(self, keep: Iterable[str]) -> Counter[str]:
        """Ofertas activas de fuentes que ya no se recolectan → inactivas (nadie las va a
        actualizar). Volver a activar la fuente las reactiva al verlas otra vez."""
        keep = set(keep)
        counts: Counter[str] = Counter()
        with self.sf() as s:
            q = select(Job).where(Job.is_active.is_(True), Job.source.not_in(keep))
            jobs = list(s.scalars(q))
            for j in jobs:
                counts[j.source] += 1
            self._deactivate(s, jobs)
            s.commit()
        if counts:
            log.info("disabled sources deactivated", **dict(counts))
        return counts

    # ------------------------------------------------------------------ intervalo mínimo
    def _too_soon(self, s: Session, source: str) -> str | None:
        minutes = self.cfg.min_interval_minutes.get(source)
        if not minutes:
            return None
        last = s.scalars(
            select(Run.started_at)
            .where(Run.source == source, Run.status.in_(("ok", "partial")))
            .order_by(Run.started_at.desc())
            .limit(1)
        ).first()
        if last is None:
            return None
        nxt = aware(last) + timedelta(minutes=minutes)
        if self.now() < nxt:
            return (f"intervalo mínimo de {minutes} min (términos de la fuente); "
                    f"próxima a partir de {nxt.astimezone().strftime('%H:%M')}")  # fmt: skip
        return None

    # ------------------------------------------------------------------ una fuente
    def run_source(self, source: JobSource, http: HttpClient) -> SourceRunResult:
        """Recolecta una fuente y deja constancia en `runs`. Un fallo no detiene el resto."""
        name = source.name
        with self.sf() as s:
            reason = getattr(source, "skip_reason", None) or self._too_soon(s, name)
            run = Run(source=name, started_at=self.now())
            s.add(run)
            if reason:
                run.status, run.finished_at, run.stats = "skipped", self.now(), {}
                run.errors = [{"scope": None, "error": reason}]
                s.commit()
                return SourceRunResult(name, run.id, "skipped", {}, [], reason)
            s.commit()

            tally = _Tally()
            ctx = FetchContext(http=http, known_ids=self._known_ids(s, name),
                               max_pages=self.cfg.max_pages.get(name))  # fmt: skip
            try:
                for res in source.fetch(ctx):
                    self._save_scope(s, source, res, tally)
            except Exception as exc:  # noqa: BLE001  (fallo inesperado de la fuente entera)
                s.rollback()
                tally.scopes_err += 1
                tally.errors.append({"scope": None, "error": describe_error(exc)})
                log.error("source failed", source=name, error=describe_error(exc))
            if not source.complete_listing and tally.scopes_ok:
                tally.stats["deactivated"] += self._expire_stale(s, name)
            return self._finish_run(s, run.id, name, tally)

    def _known_ids(self, s: Session, source: str) -> set[str]:
        """Ofertas de la fuente que ya tienen descripción (no hace falta pedir su detalle)."""
        rows = s.execute(select(Job.external_id).where(
            Job.source == source, Job.description_text.is_not(None)))  # fmt: skip
        return {e for (e,) in rows}

    def _save_scope(
        self, s: Session, source: JobSource, res: ScopeResult, tally: _Tally
    ) -> None:
        """Guarda las ofertas de un ámbito (una empresa, una consulta…)."""
        if not res.ok:
            tally.scopes_err += 1
            tally.errors.append({"scope": res.scope, "error": res.error})
            log.warning("source scope failed", source=source.name, scope=res.scope,
                        error=res.error)  # fmt: skip
            return
        tally.scopes_ok += 1
        seen: set[str] = set()
        for raw in res.jobs:
            seen.add(self._save_job(s, raw, res.scope, tally))
        if source.complete_listing and res.complete:
            tally.stats["deactivated"] += self._mark_missing(s, source.name, res.scope, seen)
        s.commit()

    def _save_job(self, s: Session, raw: RawJob, scope: str | None, tally: _Tally) -> str:
        """Inserta o actualiza una oferta y la cuenta. Devuelve su id externo."""
        stats = tally.stats
        stats["fetched"] += 1
        try:
            with s.begin_nested():  # si esta oferta falla, solo se deshace ella
                out = self.upsert(s, raw)
        except Exception as exc:  # noqa: BLE001
            stats["job_errors"] += 1
            if len(tally.errors) < MAX_ERRORS_PER_RUN:
                tally.errors.append({"scope": scope, "job": raw.external_id,
                                     "error": describe_error(exc)})  # fmt: skip
            return str(raw.external_id)
        stats[out.kind] += 1
        if out.reactivated:
            stats["reactivated"] += 1
        if out.kind == "new":
            stats[out.job.seniority.value] += 1
            if out.job.is_relevant:
                stats["relevant_new"] += 1
                stats[f"relevant_{out.job.seniority.value}"] += 1
        return out.job.external_id

    def _finish_run(self, s: Session, run_id: int, name: str, tally: _Tally) -> SourceRunResult:
        if tally.scopes_err and not tally.scopes_ok:
            status = "failed"
        elif tally.scopes_err:
            status = "partial"
        else:
            status = "ok"
        stats = tally.stats
        run = s.get(Run, run_id)
        assert run is not None
        run.status = status
        run.finished_at = self.now()
        run.fetched = stats["fetched"]
        run.new = stats["new"]
        run.updated = stats["updated"]
        run.stats = dict(stats)
        run.errors = tally.errors or None
        s.commit()
        log.info("source done", source=name, status=status, **dict(stats))
        return SourceRunResult(name, run.id, status, dict(stats), tally.errors)

    def run(self, sources: list[JobSource], http: HttpClient) -> list[SourceRunResult]:
        results = []
        for src in sources:
            try:
                results.append(self.run_source(src, http))
            except Exception as exc:  # noqa: BLE001  (defensa final: nunca tumbar el resto)
                log.error("source crashed", source=src.name, error=describe_error(exc))
                results.append(SourceRunResult(src.name, None, "failed", {},
                                               [{"scope": None, "error": describe_error(exc)}]))
        return results

    # ------------------------------------------------------------------ manual
    def add_manual(self, raw: RawJob) -> UpsertOutcome:
        with self.sf() as s:
            run = Run(source="manual", started_at=self.now())
            s.add(run)
            out = self.upsert(s, raw)
            run.status, run.finished_at, run.fetched = "ok", self.now(), 1
            run.new = 1 if out.kind == "new" else 0
            run.updated = 1 if out.kind == "updated" else 0
            run.stats = {"fetched": 1, out.kind: 1}
            s.commit()
            s.refresh(out.job)
            return out

    def add_manual_batch(self, raws: list[RawJob]) -> Counter[str]:
        """Varias ofertas manuales (p. ej. de alertas de email) con una sola fila en `runs`."""
        counts: Counter[str] = Counter()
        with self.sf() as s:
            run = Run(source="manual", started_at=self.now())
            s.add(run)
            for raw in raws:
                try:
                    counts[self.upsert(s, raw).kind] += 1
                except ValueError:
                    counts["invalid"] += 1
            run.status, run.finished_at, run.fetched = "ok", self.now(), len(raws)
            run.new = counts["new"]
            run.updated = counts["updated"]
            run.stats = {"fetched": len(raws), **counts}
            s.commit()
        return counts

