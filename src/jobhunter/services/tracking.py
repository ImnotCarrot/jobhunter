"""Seguimiento de candidaturas y vistas de lectura para la interfaz (bandeja, detalle, kanban).

Todo devuelve dataclasses planas (sin objetos ORM): la interfaz las usa en otro hilo y no
debe disparar cargas perezosas contra la sesión. La lógica de estados vive aquí, no en la UI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.cv.tailor import JobInfo, offer_lang
from jobhunter.db.base import utcnow
from jobhunter.db.models import (
    Application,
    ApplicationState,
    Document,
    Job,
    RemoteType,
    Seniority,
    UserFeedback,
)
from jobhunter.pipeline.analyze import load_requirements
from jobhunter.pipeline.normalize import is_truncated

STATES: list[ApplicationState] = list(ApplicationState)
STATE_LABELS: dict[ApplicationState, str] = {
    ApplicationState.NEW: "Nueva",
    ApplicationState.VIEWED: "Vista",
    ApplicationState.INTERESTING: "Me interesa",
    ApplicationState.PREPARING: "Preparando",
    ApplicationState.READY: "Lista",
    ApplicationState.APPLIED: "Enviada",
    ApplicationState.INTERVIEW: "Entrevista",
    ApplicationState.OFFER: "Oferta",
    ApplicationState.REJECTED: "Rechazada",
    ApplicationState.DISCARDED: "Descartada",
}
# Al generar documentos, estas pasan solas a `preparing`; el resto no se toca.
AUTO_PREPARING_FROM = {
    ApplicationState.NEW,
    ApplicationState.VIEWED,
    ApplicationState.INTERESTING,
}


class TrackingError(Exception):
    """Operación de seguimiento no válida; mensaje para mostrar tal cual."""


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite devuelve fechas sin zona; se guardaron en UTC."""
    if dt is not None and dt.tzinfo is None:
        from datetime import UTC

        return dt.replace(tzinfo=UTC)
    return dt


# --------------------------------------------------------------------------- dataclasses


@dataclass(frozen=True)
class DocInfo:
    id: int
    kind: str
    version: int
    created_at: datetime | None
    path_pdf: str | None
    model: str | None
    ok: bool | None  # resultado del validador (None si no consta)

    @classmethod
    def from_row(cls, d: Document) -> DocInfo:
        rep = d.validator_report or {}
        ok = rep.get("ok") if isinstance(rep, dict) else None
        return cls(d.id, d.kind.value, d.version, _aware(d.created_at), d.path_pdf, d.model, ok)

    @property
    def label(self) -> str:
        when = self.created_at.astimezone().strftime("%d/%m/%Y %H:%M") if self.created_at else "?"
        return f"v{self.version} · {when}"


@dataclass(frozen=True)
class InboxRow:
    job_id: int
    title: str
    company: str
    source: str
    location: str
    remote_type: str
    seniority: str
    score: float | None
    excluded: bool
    first_seen_at: datetime | None
    posted_at: datetime | None
    state: str
    feedback: str | None
    summary: str = ""  # resumen del desglose de la puntuación


@dataclass
class InboxFilters:
    sources: list[str] | None = None
    seniority: list[str] | None = None
    remote: list[str] | None = None
    since: datetime | None = None
    company: str = ""
    states: list[str] | None = None  # None = todos salvo descartadas
    include_excluded: bool = False  # las que no pasan el filtro duro del ranking
    include_disliked: bool = False
    max_age_days: int | None = None  # oculta las más antiguas de N días (sin fecha: se muestran)
    limit: int = 500


@dataclass(frozen=True)
class ApplicationRow:
    job_id: int
    title: str
    company: str
    state: str
    score: float | None
    notes: str
    applied_at: datetime | None
    updated_at: datetime | None
    cv: DocInfo | None  # última versión generada
    letter: DocInfo | None
    sent_cv: DocInfo | None  # versión congelada al enviar
    sent_letter: DocInfo | None
    stale: bool  # applied sin novedades tras N días


@dataclass
class JobDetail:
    job_id: int
    title: str
    company: str
    url: str
    source: str
    location: str
    remote_type: str
    seniority: str
    seniority_reason: str
    relevance_reason: str
    description: str
    posted_at: datetime | None
    first_seen_at: datetime | None
    feedback: str | None
    state: str
    notes: str
    applied_at: datetime | None
    requirements: dict[str, Any] | None
    analysis_meta: dict[str, Any] | None
    breakdown: dict[str, Any] | None
    offer_language: str = "es"
    documents: list[DocInfo] = field(default_factory=list)
    truncated: bool = False  # la fuente solo dio un recorte (o nada) de la descripción

    def latest(self, kind: str) -> DocInfo | None:
        docs = [d for d in self.documents if d.kind == kind]
        return max(docs, key=lambda d: d.version) if docs else None


# --------------------------------------------------------------------------- consultas


def _state_of(job: Job) -> ApplicationState:
    return job.application.state if job.application else ApplicationState.NEW


def _base_inbox_query(f: InboxFilters):  # noqa: ANN202
    q = (
        select(Job, Application)
        .outerjoin(Application, Application.job_id == Job.id)
        .where(Job.is_active.is_(True), Job.is_relevant.is_(True), Job.duplicate_of_id.is_(None))
    )
    if f.sources:
        q = q.where(Job.source.in_(f.sources))
    if f.seniority:
        q = q.where(Job.seniority.in_([Seniority(x) for x in f.seniority]))
    elif not f.include_excluded:  # piden demasiada experiencia: solo si se filtra por ellas
        q = q.where(Job.seniority != Seniority.SENIOR)
    if f.remote:
        q = q.where(Job.remote_type.in_([RemoteType(x) for x in f.remote]))
    if f.since is not None:
        q = q.where(Job.first_seen_at >= f.since)
    if f.max_age_days is not None:
        cutoff = utcnow() - timedelta(days=f.max_age_days)
        q = q.where(or_(Job.posted_at.is_(None), Job.posted_at >= cutoff))
    if f.company.strip():
        q = q.where(func.lower(Job.company).contains(f.company.strip().lower()))
    if f.states:
        wanted = [ApplicationState(x) for x in f.states]
        cond = Application.state.in_(wanted)
        if ApplicationState.NEW in wanted:
            cond = or_(cond, Application.id.is_(None))
        q = q.where(cond)
    else:
        q = q.where(or_(Application.id.is_(None), Application.state != ApplicationState.DISCARDED))
    if not f.include_disliked:
        q = q.where(or_(Job.user_feedback.is_(None), Job.user_feedback != UserFeedback.DISLIKE))
    return q


def inbox(sf: sessionmaker[Session], f: InboxFilters | None = None) -> list[InboxRow]:
    """Ofertas activas, relevantes y sin duplicados, ordenadas por puntuación."""
    f = f or InboxFilters()
    q = _base_inbox_query(f).order_by(
        Job.score.is_(None), Job.score.desc(), Job.first_seen_at.desc(), Job.id.desc()
    )
    rows: list[InboxRow] = []
    with sf() as s:
        for job, app in s.execute(q):
            bd = job.score_breakdown or {}
            excluded = bool(bd.get("excluded"))
            # Pedir expresamente las descartadas por experiencia también las enseña.
            asked = bool(f.seniority) and Seniority.SENIOR.value in f.seniority
            wanted = f.include_excluded or (asked and job.seniority == Seniority.SENIOR)
            if excluded and not wanted:
                continue
            rows.append(
                InboxRow(
                    job.id, job.title, job.company, job.source, job.location or "",
                    job.remote_type.value, job.seniority.value,
                    None if excluded else job.score, excluded,
                    _aware(job.first_seen_at), _aware(job.posted_at),
                    (app.state if app else ApplicationState.NEW).value,
                    job.user_feedback.value if job.user_feedback else None,
                    str(bd.get("summary") or ""),
                )  # fmt: skip
            )
            if len(rows) >= f.limit:
                break
    return rows


def count_new_since(sf: sessionmaker[Session], since: datetime | None) -> int:
    """Ofertas relevantes vistas por primera vez desde `since` (la última sesión)."""
    if since is None:
        return 0
    with sf() as s:
        return s.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.is_active.is_(True),
                Job.is_relevant.is_(True),
                Job.duplicate_of_id.is_(None),
                Job.seniority != Seniority.SENIOR,
                Job.first_seen_at >= since,
            )
        ) or 0


def job_detail(sf: sessionmaker[Session], job_id: int) -> JobDetail:
    with sf() as s:
        j = s.get(Job, job_id)
        if j is None:
            raise TrackingError(f"No existe la oferta #{job_id}.")
        req = load_requirements(j)
        app = j.application
        docs = sorted(
            (DocInfo.from_row(d) for d in j.documents), key=lambda d: (d.kind, d.version)
        )
        return JobDetail(
            j.id, j.title, j.company, j.url, j.source, j.location or "", j.remote_type.value,
            j.seniority.value, j.seniority_reason or "", j.relevance_reason or "",
            j.description_text or "", _aware(j.posted_at), _aware(j.first_seen_at),
            j.user_feedback.value if j.user_feedback else None,
            _state_of(j).value, (app.notes or "") if app else "",
            _aware(app.applied_at) if app else None,
            req.model_dump() if req is not None else None,
            dict(j.analysis_meta) if j.analysis_meta else None,
            dict(j.score_breakdown) if j.score_breakdown else None,
            offer_lang(JobInfo(j.id, j.title, j.company, j.description_text or "", req)),
            docs,
            is_truncated(j.source, j.description_text, j.source_meta),
        )  # fmt: skip


def _latest_docs(s: Session, job_id: int) -> dict[str, Document]:
    out: dict[str, Document] = {}
    for d in s.scalars(
        select(Document).where(Document.job_id == job_id).order_by(Document.version)
    ):
        out[d.kind.value] = d
    return out


def latest_documents(sf: sessionmaker[Session], job_id: int) -> dict[str, DocInfo]:
    with sf() as s:
        return {k: DocInfo.from_row(d) for k, d in _latest_docs(s, job_id).items()}


def can_mark_ready(sf: sessionmaker[Session], job_id: int) -> tuple[bool, str]:
    """`ready` exige CV y carta exportados (con PDF)."""
    docs = latest_documents(sf, job_id)
    missing = [
        name
        for kind, name in (("cv", "el CV adaptado"), ("letter", "la carta"))
        if kind not in docs or not docs[kind].path_pdf
    ]
    if missing:
        return False, f"Falta {' y '.join(missing)} exportado(s) en PDF."
    return True, ""


# --------------------------------------------------------------------------- cambios


def _get_or_create(s: Session, job_id: int) -> Application:
    job = s.get(Job, job_id)
    if job is None:
        raise TrackingError(f"No existe la oferta #{job_id}.")
    if job.application is None:
        job.application = Application(job_id=job_id, state=ApplicationState.NEW)
        s.flush()
    return job.application


def set_state(
    sf: sessionmaker[Session],
    job_id: int,
    state: str | ApplicationState,
    *,
    now: datetime | None = None,
) -> str:
    """Cambia el estado. `ready` exige CV y carta; `applied` fija la fecha y congela versiones."""
    new = ApplicationState(state)
    if new == ApplicationState.READY:
        ok, why = can_mark_ready(sf, job_id)
        if not ok:
            raise TrackingError(f"No se puede marcar como lista: {why}")
    with sf() as s:
        app = _get_or_create(s, job_id)
        if app.state == new:
            return new.value
        docs = _latest_docs(s, job_id)  # antes de modificar: evita un autoflush intermedio
        stamp = now or utcnow()
        app.state = new
        if new == ApplicationState.APPLIED:
            app.applied_at = app.applied_at or stamp
            app.sent_cv_document_id = docs["cv"].id if "cv" in docs else None
            app.sent_letter_document_id = docs["letter"].id if "letter" in docs else None
        app.updated_at = stamp
        s.commit()
        return new.value


def mark_viewed(sf: sessionmaker[Session], job_id: int) -> bool:
    """Al abrir la ficha: `new` (con o sin fila) pasa a `viewed`. Devuelve si cambió."""
    with sf() as s:
        app = _get_or_create(s, job_id)
        if app.state != ApplicationState.NEW:
            return False
        app.state = ApplicationState.VIEWED
        app.updated_at = utcnow()
        s.commit()
        return True


def mark_preparing(sf: sessionmaker[Session], job_id: int) -> str:
    """Al pedir un CV o una carta: new/interesting → preparing (el resto se respeta)."""
    with sf() as s:
        app = _get_or_create(s, job_id)
        if app.state in AUTO_PREPARING_FROM:
            app.state = ApplicationState.PREPARING
            app.updated_at = utcnow()
        state = app.state.value
        s.commit()
        return state


def set_notes(sf: sessionmaker[Session], job_id: int, notes: str) -> None:
    with sf() as s:
        app = _get_or_create(s, job_id)
        if (app.notes or "") != notes:
            app.notes = notes
            app.updated_at = utcnow()
        s.commit()


def list_applications(
    sf: sessionmaker[Session],
    *,
    stale_days: int,
    states: list[str] | None = None,
    now: datetime | None = None,
) -> list[ApplicationRow]:
    """Candidaturas con fila en `applications` (las ofertas que ya has tocado)."""
    now = now or utcnow()
    limit = now - timedelta(days=stale_days)
    q = select(Application).join(Job).order_by(Application.updated_at.desc())
    if states:
        q = q.where(Application.state.in_([ApplicationState(x) for x in states]))
    else:  # «vista» solo es una marca de la Bandeja
        q = q.where(Application.state != ApplicationState.VIEWED)
    out: list[ApplicationRow] = []
    with sf() as s:
        for app in s.scalars(q):
            j = app.job
            docs = _latest_docs(s, j.id)
            updated = _aware(app.updated_at)
            out.append(
                ApplicationRow(
                    j.id, j.title, j.company, app.state.value, j.score, app.notes or "",
                    _aware(app.applied_at), updated,
                    DocInfo.from_row(docs["cv"]) if "cv" in docs else None,
                    DocInfo.from_row(docs["letter"]) if "letter" in docs else None,
                    DocInfo.from_row(app.sent_cv) if app.sent_cv else None,
                    DocInfo.from_row(app.sent_letter) if app.sent_letter else None,
                    app.state == ApplicationState.APPLIED and updated is not None
                    and updated < limit,
                )  # fmt: skip
            )
    return out
