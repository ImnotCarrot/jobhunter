"""InfoJobs, API oficial (developer.infojobs.net).

- Listado `GET /api/9/offer` y detalle `GET /api/7/offer/{id}`: operaciones públicas, solo
  autenticación de aplicación (HTTP Basic con `INFOJOBS_CLIENT_ID` /
  `INFOJOBS_CLIENT_SECRET` de `.env`). Leído en la documentación el 2026-12-03; sin claves
  la API responde 401. **Formato de respuesta pendiente de verificar con claves reales.**
- El listado no trae la descripción: el detalle se pide solo de las ofertas que aún no
  tenemos, con un tope por ejecución. Las que no caben no se entregan todavía y entran en
  la siguiente (así nunca se guarda una oferta vacía para siempre).
- Un scope por consulta (`q`); si una falla, las demás siguen.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from typing import Any

from jobhunter.sources.adzuna import DEFAULT_QUERIES
from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, SourceError, describe_error
from jobhunter.sources.http import HttpStatusError

LIST_API = "https://api.infojobs.net/api/9/offer"
DETAIL_API = "https://api.infojobs.net/api/7/offer/{id}"
PAGE_SIZE = 50  # la documentación recomienda no pasar de 50
SINCE = "_15_DAYS"
MAX_DETAILS_PER_RUN = 60


class InfoJobsSource:
    name = "infojobs"
    complete_listing = False

    def __init__(
        self, client_id: str, client_secret: str, queries: tuple[str, ...] = DEFAULT_QUERIES
    ) -> None:
        token = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
        self._headers = {"Authorization": f"Basic {token}"}
        self.queries = queries

    @classmethod
    def from_env(cls) -> InfoJobsSource:
        from dotenv import dotenv_values

        from jobhunter.config import get_paths

        env = {**dotenv_values(get_paths().root / ".env"), **os.environ}
        cid, secret = env.get("INFOJOBS_CLIENT_ID"), env.get("INFOJOBS_CLIENT_SECRET")
        if not cid or not secret:
            raise SourceError("faltan INFOJOBS_CLIENT_ID y/o INFOJOBS_CLIENT_SECRET en .env")
        return cls(cid, secret)

    def fetch(self, ctx: FetchContext) -> Iterator[ScopeResult]:
        seen: set[str] = set()
        budget = [MAX_DETAILS_PER_RUN]
        for query in self.queries:
            try:
                jobs = self._fetch_query(ctx, query, seen, budget)
            except Exception as exc:  # noqa: BLE001
                yield ScopeResult(scope=query, error=describe_error(exc))
                continue
            yield ScopeResult(scope=query, jobs=jobs, complete=False)

    def _fetch_query(
        self, ctx: FetchContext, query: str, seen: set[str], budget: list[int]
    ) -> list[RawJob]:
        jobs: list[RawJob] = []
        for page in range(1, (ctx.max_pages or 2) + 1):
            data = ctx.http.get_json(
                LIST_API,
                params={"q": query, "page": page, "maxResults": PAGE_SIZE,
                        "sinceDate": SINCE, "order": "updated-desc"},
                headers=self._headers,
            )  # fmt: skip
            for offer in data.get("offers") or []:
                oid = str(offer.get("id") or "")
                if not oid or oid in seen:
                    continue
                detail = None
                if oid not in ctx.known_ids:
                    if budget[0] <= 0:
                        continue
                    budget[0] -= 1
                    try:
                        detail = ctx.http.get_json(
                            DETAIL_API.format(id=oid), headers=self._headers
                        )
                    except HttpStatusError as exc:
                        if exc.status in (401, 403, 429):
                            raise
                        continue  # oferta retirada entre el listado y el detalle
                seen.add(oid)
                if job := parse_offer(offer, detail, query):
                    jobs.append(job)
            if page >= int(data.get("totalPages") or 0):
                break
        return jobs


def _value(obj: Any) -> str | None:
    """Campos de diccionario de InfoJobs: `{id, value}`."""
    value = obj.get("value") if isinstance(obj, dict) else None
    return str(value).strip() or None if value else None


def _remote_hint(teleworking: str | None) -> str | None:
    t = (teleworking or "").lower()
    if "solo teletrabajo" in t:
        return "remote"
    if "híbrido" in t or "hibrido" in t or "posible" in t:
        return "hybrid"
    if "presencial" in t:
        return "onsite"
    return None


def _description(detail: dict[str, Any], experience: str | None) -> str:
    skills = ", ".join(
        s["skill"] for s in detail.get("skillsList") or [] if isinstance(s, dict) and s.get("skill")
    )
    parts = [
        detail.get("description"),
        f"Requisitos mínimos:\n{detail['minRequirements']}" if detail.get("minRequirements")
        else None,
        f"Requisitos deseables:\n{detail['desiredRequirements']}"
        if detail.get("desiredRequirements") else None,
        f"Conocimientos: {skills}" if skills else None,
        f"Experiencia mínima: {experience}" if experience else None,
    ]  # fmt: skip
    return "\n\n".join(p for p in parts if p)


def parse_offer(
    offer: dict[str, Any], detail: dict[str, Any] | None, scope: str | None = None
) -> RawJob | None:
    title, url = str(offer.get("title") or "").strip(), offer.get("link") or ""
    if not title or not url:
        return None
    province = _value(offer.get("province"))
    places = [p for p in (offer.get("city"), province) if p]
    if places:
        places.append("España")
    experience = _value(offer.get("experienceMin"))
    no_experience = bool(experience) and "no requerida" in experience.lower()
    return RawJob(
        source="infojobs",
        external_id=str(offer["id"]),
        url=url,
        title=title,
        company=str((offer.get("author") or {}).get("name") or "").strip(),
        scope=scope,
        location=", ".join(dict.fromkeys(places)) or None,
        remote_hint=_remote_hint(_value(offer.get("teleworking"))),
        description_text=_description(detail, experience) if detail else None,
        posted_at=offer.get("published") or offer.get("updated"),
        extra={
            "seniority_hint": "entry_level" if no_experience else None,
            "contract_type": _value(offer.get("contractType")),
            "salary": offer.get("salaryDescription"),
        },
    )
