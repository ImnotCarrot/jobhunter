"""Resumen diario: cuántas ofertas nuevas hay y cuáles destacan (sin tocar la red ni el LLM)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from jobhunter.db.base import utcnow
from jobhunter.services import tracking


@dataclass(frozen=True)
class DigestItem:
    job_id: int
    title: str
    company: str
    score: float | None


@dataclass(frozen=True)
class Digest:
    count: int
    top: list[DigestItem] = field(default_factory=list)
    stale_applications: int = 0

    @property
    def is_empty(self) -> bool:
        return self.count == 0 and self.stale_applications == 0

    @property
    def top_job_id(self) -> int | None:
        return self.top[0].job_id if self.top else None

    @property
    def title(self) -> str:
        if self.count:
            plural = "s" if self.count != 1 else ""
            return f"JobHunter: {self.count} oferta{plural} nueva{plural}"
        return "JobHunter: candidaturas sin novedades"

    @property
    def message(self) -> str:
        lines = []
        for it in self.top:
            sc = f" ({it.score:.0f})" if it.score is not None else ""
            lines.append(f"{it.title[:60]} — {it.company[:30]}{sc}")
        if self.stale_applications:
            n = self.stale_applications
            lines.append(f"{n} candidatura{'s' if n != 1 else ''} sin novedades.")
        return "\n".join(lines) or "Sin novedades."


def build_digest(
    sf: sessionmaker[Session],
    since: datetime | None = None,
    *,
    stale_days: int = 10,
    top_n: int = 3,
    now: datetime | None = None,
) -> Digest:
    """Ofertas vistas por primera vez desde `since` (por defecto, 24 h) ordenadas por puntuación."""
    now = now or utcnow()
    since = since or now - timedelta(hours=24)
    rows = tracking.inbox(sf, tracking.InboxFilters(since=since, limit=1000))
    top = [DigestItem(r.job_id, r.title, r.company, r.score) for r in rows[:top_n]]
    stale = sum(1 for a in tracking.list_applications(sf, stale_days=stale_days) if a.stale)
    return Digest(count=len(rows), top=top, stale_applications=stale)
