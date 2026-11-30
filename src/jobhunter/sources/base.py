"""Contrato común de las fuentes de ofertas.

Una fuente solo hace E/S y parseo: devuelve `RawJob` sin lógica de negocio. La
normalización, deduplicación y clasificación viven en `jobhunter.pipeline`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from jobhunter.sources.http import HttpClient


class SourceError(Exception):
    """Fallo de una fuente (o de un scope de una fuente) con mensaje legible."""


@dataclass
class RawJob:
    source: str
    external_id: str
    url: str
    title: str
    company: str
    scope: str | None = None
    location: str | None = None
    # Pista de modalidad tal como la da la fuente ("remote", "Hybrid", True…), o None.
    remote_hint: Any = None
    country_code: str | None = None
    description_html: str | None = None
    description_text: str | None = None
    # ISO 8601, epoch (s o ms) o datetime; normalize() lo interpreta.
    posted_at: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ScopeResult:
    """Ofertas de un scope (p. ej. una empresa) o el error que impidió obtenerlas."""

    scope: str | None
    jobs: list[RawJob] = field(default_factory=list)
    error: str | None = None
    # False si este scope se recortó (paginación con tope): no se marcan desaparecidas.
    complete: bool = True

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class FetchContext:
    http: HttpClient
    # external_id ya guardados (con descripción): permite saltarse peticiones de detalle.
    known_ids: set[str] = field(default_factory=set)
    max_pages: int | None = None


@runtime_checkable
class JobSource(Protocol):
    name: str
    # True si cada scope devuelve el listado completo (se pueden detectar ofertas que
    # desaparecen). False en agregadores paginados/recortados.
    complete_listing: bool

    def fetch(self, ctx: FetchContext) -> Iterable[ScopeResult]: ...


def describe_error(exc: BaseException) -> str:
    msg = str(exc).strip() or exc.__class__.__name__
    if not isinstance(exc, SourceError):
        msg = f"{exc.__class__.__name__}: {msg}"
    return msg[:500]
