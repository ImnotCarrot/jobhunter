"""Capgemini: API de ofertas de su web para clientes automáticos. Verificada el 2026-12-03.

- `GET https://www.capgemini.com/wp-json/llm/v1/jobs?country_code=es-es&page=N&size=50` y
  detalle `/jobs/{id}`. Sin clave; su robots.txt permite expresamente `/wp-json/llm/v1/`.
- Condiciones de uso (§6): copia para uso personal y no comercial.
- Solo España. Trae todas las profesiones: el filtro de relevancia se queda con las IT.
- El detalle se pide siempre (son pocas decenas): el nivel de experiencia solo viene ahí.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, describe_error

CAPGEMINI_API = "https://www.capgemini.com/wp-json/llm/v1/jobs"
COUNTRY = "es-es"
PAGE_SIZE = 50
MAX_PAGES = 6


class CapgeminiSource:
    name = "capgemini"
    complete_listing = True

    def fetch(self, ctx: FetchContext) -> Iterator[ScopeResult]:
        try:
            yield self._fetch(ctx)
        except Exception as exc:  # noqa: BLE001
            yield ScopeResult(scope=COUNTRY, error=describe_error(exc))

    def _fetch(self, ctx: FetchContext) -> ScopeResult:
        items: list[dict[str, Any]] = []
        total = 0
        for page in range(1, MAX_PAGES + 1):
            data = ctx.http.get_json(
                CAPGEMINI_API, params={"country_code": COUNTRY, "page": page, "size": PAGE_SIZE}
            )
            total = int(data.get("count") or 0)
            batch = data.get("items") or []
            items.extend(batch)
            if not batch or page >= int(data.get("total_pages") or 0):
                break
        jobs: list[RawJob] = []
        complete = len(items) >= total
        for item in items:
            if not item.get("id"):
                continue
            try:
                detail = ctx.http.get_json(f"{CAPGEMINI_API}/{quote(str(item['id']), safe='+')}")
            except Exception:  # noqa: BLE001 - una oferta rota no para el resto
                complete = False
                continue
            if job := parse_job(item, detail):
                jobs.append(job)
        return ScopeResult(scope=COUNTRY, jobs=jobs, complete=complete)


def _seniority_hint(level: str) -> str | None:
    t = level.lower()
    if any(w in t for w in ("student", "graduate", "estudiante", "graduad", "beca")):
        return "graduate"
    if "executive" in t or "directiv" in t:
        return "executive"
    if "experienc" in t:
        return "experienced"
    return None


def parse_job(item: dict[str, Any], detail: dict[str, Any]) -> RawJob | None:
    title = str(detail.get("title") or item.get("title") or "").strip()
    url = detail.get("canonical_url") or item.get("html_url") or ""
    if not title or not url:
        return None
    location = detail.get("location") or item.get("location")
    level = str(detail.get("experience_level") or "")
    return RawJob(
        source="capgemini",
        external_id=str(item["id"]),
        url=url,
        title=title,
        company=str(detail.get("brand") or item.get("brand") or "Capgemini"),
        scope=COUNTRY,
        location=f"{location}, España" if location else "España",
        country_code="ES",
        description_text=detail.get("content") or detail.get("summary"),
        extra={
            "seniority_hint": _seniority_hint(level),
            "experience_level": level or None,
            "contract_type": detail.get("contract_type") or None,
            "communities": detail.get("professional_communities") or None,
        },
    )
