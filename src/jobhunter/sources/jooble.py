"""Jooble (agregador con API oficial, clave por formulario). Verificado el 2026-12-03.

- `POST https://jooble.org/api/{clave}` con `{"keywords", "location", "page"}`. La clave va en
  la ruta: `http.safe_url` la oculta en logs y errores. Cupo: 100 peticiones al día.
- La clave recibida solo cubre el índice de `jooble.org` (sobre todo EE. UU.): con
  `location: "Spain"` devuelve muy pocas ofertas y `es.jooble.org` la rechaza (403).
- Solo entrega un fragmento (~300 caracteres) de la descripción.
- Un scope por consulta; si una falla, las demás siguen.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, SourceError, describe_error

JOOBLE_API = "https://jooble.org/api/{key}"
LOCATION = "Spain"
# Pocas y amplias: el cupo diario es corto y hay pocos resultados para España.
DEFAULT_QUERIES = ("developer", "software engineer", "junior", "programador")


class JoobleSource:
    name = "jooble"
    complete_listing = False

    def __init__(self, api_key: str, queries: tuple[str, ...] = DEFAULT_QUERIES) -> None:
        self._url = JOOBLE_API.format(key=api_key)
        self.queries = queries

    @classmethod
    def from_env(cls) -> JoobleSource:
        from dotenv import dotenv_values

        from jobhunter.config import get_paths

        env = {**dotenv_values(get_paths().root / ".env"), **os.environ}
        if not (key := env.get("JOOBLE_API_KEY")):
            raise SourceError("falta JOOBLE_API_KEY en .env")
        return cls(key)

    def fetch(self, ctx: FetchContext) -> Iterator[ScopeResult]:
        seen: set[str] = set()
        for query in self.queries:
            try:
                jobs = self._fetch_query(ctx, query, seen)
            except Exception as exc:  # noqa: BLE001
                yield ScopeResult(scope=query, error=describe_error(exc))
                continue
            yield ScopeResult(scope=query, jobs=jobs, complete=False)

    def _fetch_query(self, ctx: FetchContext, query: str, seen: set[str]) -> list[RawJob]:
        jobs: list[RawJob] = []
        received = 0
        for page in range(1, (ctx.max_pages or 2) + 1):
            data = ctx.http.request(
                "POST",
                self._url,
                json_body={"keywords": query, "location": LOCATION, "page": str(page)},
            ).json()
            batch = data.get("jobs") or []
            received += len(batch)
            for job in parse_jooble(data, query):
                if job.external_id not in seen:
                    seen.add(job.external_id)
                    jobs.append(job)
            if not batch or received >= int(data.get("totalCount") or 0):
                break
        return jobs


def parse_jooble(data: dict[str, Any], scope: str | None = None) -> list[RawJob]:
    out: list[RawJob] = []
    for j in data.get("jobs") or []:
        title, url = str(j.get("title") or "").strip(), j.get("link") or ""
        if not j.get("id") or not title or not url:
            continue
        out.append(RawJob(
            source="jooble",
            external_id=str(j["id"]),
            url=url,
            title=title,
            company=str(j.get("company") or "").strip(),
            scope=scope,
            # «Kingdom of Spain» = España sin ciudad; las reglas lo tomarían por un lugar.
            location=(j.get("location") or "").replace("Kingdom of Spain", "Spain") or None,
            description_html=j.get("snippet") or None,
            posted_at=j.get("updated"),
            extra={"salary": j.get("salary") or None, "origin": j.get("source"),
                   "contract_type": j.get("type") or None, "truncated_description": True},
        ))  # fmt: skip
    return out
