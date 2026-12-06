"""Modelos SQLAlchemy (ver docs/ARCHITECTURE.md, sección "Modelo de datos")."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from jobhunter.db.base import Base, utcnow


class Seniority(enum.StrEnum):
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    UNKNOWN = "unknown"


class RemoteType(enum.StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class UserFeedback(enum.StrEnum):
    LIKE = "like"
    DISLIKE = "dislike"


class ApplicationState(enum.StrEnum):
    NEW = "new"
    VIEWED = "viewed"
    INTERESTING = "interesting"
    PREPARING = "preparing"
    READY = "ready"
    APPLIED = "applied"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    DISCARDED = "discarded"


class DocumentKind(enum.StrEnum):
    CV = "cv"
    LETTER = "letter"


def _enum(cls: type[enum.StrEnum], name: str) -> Enum:
    """Enum guardado como texto + CHECK (portable y fácil de migrar en SQLite)."""
    return Enum(
        cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


DT = DateTime(timezone=True)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("source", "external_id"),
        Index("ix_jobs_source_scope_active", "source", "scope", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(50))
    external_id: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text, index=True)
    title: Mapped[str] = mapped_column(String(500))
    company: Mapped[str] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(255))
    remote_type: Mapped[RemoteType] = mapped_column(
        _enum(RemoteType, "remote_type"), default=RemoteType.UNKNOWN
    )
    description_text: Mapped[str | None] = mapped_column(Text)
    description_html: Mapped[str | None] = mapped_column(Text)
    posted_at: Mapped[datetime | None] = mapped_column(DT)
    first_seen_at: Mapped[datetime] = mapped_column(DT, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DT, default=utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    dedup_key: Mapped[str | None] = mapped_column(String(64), index=True)
    seniority: Mapped[Seniority] = mapped_column(
        _enum(Seniority, "seniority"), default=Seniority.UNKNOWN
    )
    requirements: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    score: Mapped[float | None] = mapped_column(Float)
    score_breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    user_feedback: Mapped[UserFeedback | None] = mapped_column(
        _enum(UserFeedback, "user_feedback")
    )
    # Fase 3: recolección
    seniority_reason: Mapped[str | None] = mapped_column(Text)
    is_relevant: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    relevance_reason: Mapped[str | None] = mapped_column(Text)
    missing_runs: Mapped[int] = mapped_column(Integer, default=0)
    # Subconjunto de la fuente que se descarga de una vez (p. ej. el slug de la empresa).
    scope: Mapped[str | None] = mapped_column(String(255))
    duplicate_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), index=True
    )
    # Datos extra de la fuente (pista de seniority del ATS, país, tags, salario…):
    # permiten reclasificar sin volver a descargar.
    source_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Fase 4: análisis y ranking. `analysis_meta` = modelo, versión de prompt y hash del
    # contenido analizado (si cambia la oferta o el prompt, se vuelve a analizar).
    analysis_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    analyzed_at: Mapped[datetime | None] = mapped_column(DT)
    scored_at: Mapped[datetime | None] = mapped_column(DT)
    feedback_at: Mapped[datetime | None] = mapped_column(DT)

    embeddings: Mapped[list[JobEmbedding]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    application: Mapped[Application | None] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    documents: Mapped[list[Document]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobEmbedding(Base):
    __tablename__ = "job_embeddings"

    job_id: Mapped[int] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(String(200), primary_key=True)
    vector: Mapped[bytes] = mapped_column(LargeBinary)  # float32 (array 'f')
    # Hash del texto embebido: si la oferta cambia, se recalcula.
    text_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime | None] = mapped_column(DT, default=utcnow)

    job: Mapped[Job] = relationship(back_populates="embeddings")


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), unique=True
    )
    state: Mapped[ApplicationState] = mapped_column(
        _enum(ApplicationState, "application_state"), default=ApplicationState.NEW, index=True
    )
    notes: Mapped[str | None] = mapped_column(Text)
    applied_at: Mapped[datetime | None] = mapped_column(DT)
    updated_at: Mapped[datetime] = mapped_column(DT, default=utcnow, onupdate=utcnow)
    # Fase 7: versiones de CV y carta congeladas al marcar la candidatura como `applied`.
    sent_cv_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL")
    )
    sent_letter_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL")
    )

    job: Mapped[Job] = relationship(back_populates="application")
    sent_cv: Mapped[Document | None] = relationship(foreign_keys=[sent_cv_document_id])
    sent_letter: Mapped[Document | None] = relationship(foreign_keys=[sent_letter_document_id])


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("job_id", "kind", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[DocumentKind] = mapped_column(_enum(DocumentKind, "document_kind"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    path_pdf: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    model: Mapped[str | None] = mapped_column(String(200))
    prompt_version: Mapped[str | None] = mapped_column(String(50))
    validator_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DT, default=utcnow)

    job: Mapped[Job] = relationship(back_populates="documents")


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(50), index=True)
    started_at: Mapped[datetime] = mapped_column(DT, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DT)
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list[Any] | None] = mapped_column(JSON)
    status: Mapped[str | None] = mapped_column(String(20))  # ok | partial | failed | skipped
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class HttpCache(Base):
    """Última respuesta 200 por URL, para peticiones condicionales (ETag/Last-Modified)."""

    __tablename__ = "http_cache"

    url: Mapped[str] = mapped_column(Text, primary_key=True)
    etag: Mapped[str | None] = mapped_column(String(255))
    last_modified: Mapped[str | None] = mapped_column(String(100))
    body: Mapped[bytes] = mapped_column(LargeBinary)  # zlib
    content_type: Mapped[str | None] = mapped_column(String(100))
    fetched_at: Mapped[datetime] = mapped_column(DT, default=utcnow)


class LLMCache(Base):
    __tablename__ = "llm_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    response: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DT, default=utcnow)
