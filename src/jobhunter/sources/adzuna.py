"""Adzuna (agregador con API oficial, clave gratuita). Verificado el 2026-12-02.

- Endpoint: `https://api.adzuna.com/v1/api/jobs/es/search/{página}` con `app_id` y `app_key`
  (`ADZUNA_APP_ID` / `ADZUNA_APP_KEY` en `.env`; nunca se escriben en logs ni en la caché,
  ver `http.SECRET_PARAMS`).
- La descripción llega recortada (~500 caracteres), también en el detalle
  `jobs/es/ad/{adref}`, y la web responde 403 a clientes automáticos: no se rastrea. La
  completa la copio yo desde el navegador (`pipeline/complete.py`).
- `redirect_url` lleva a la ficha de Adzuna. Se guarda esa URL y la fuente; uso personal.
- Un scope por consulta (`what`); si una falla, las demás siguen.
"""

from __future__ import annotations

import os
from typing import Any

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, SourceError, describe_error

ADZUNA_API = "https://api.adzuna.com/v1/api/jobs/es/search/{page}"
PAGE_SIZE = 50
MAX_DAYS_OLD = 30
# Consultas amplias de perfil junior; el filtro de relevancia y de seniority hace el resto.
DEFAULT_QUERIES = (
    "desarrollador junior",
    "programador junior",
    "junior software developer",
    "desarrollador java",
    "desarrollador python",
    "desarrollador full stack",
)


class AdzunaSource:
    name = "adzuna"
    complete_listing = False

    def __init__(
        self, app_id: str, app_key: str, queries: tuple[str, ...] = DEFAULT_QUERIES
    ) -> None:
        self._auth = {"app_id": app_id, "app_key": app_key}
        self.queries = queries

    @classmethod
    def from_env(cls) -> AdzunaSource:
        from dotenv import dotenv_values

        from jobhunter.config import get_paths

        env = {**dotenv_values(get_paths().root / ".env"), **os.environ}
        app_id, app_key = env.get("ADZUNA_APP_ID"), env.get("ADZUNA_APP_KEY")
        if not app_id or not app_key:
            raise SourceError("faltan ADZUNA_APP_ID y/o ADZUNA_APP_KEY en .env")
        return cls(app_id, app_key)

    def fetch(self, ctx: FetchContext):  # noqa: ANN201
        for query in self.queries:
            try:
                yield ScopeResult(scope=query, jobs=self._fetch_query(ctx, query), complete=False)
            except Exception as exc:  # noqa: BLE001
                yield ScopeResult(scope=query, error=describe_error(exc))

    def _fetch_query(self, ctx: FetchContext, query: str) -> list[RawJob]:
        jobs: list[RawJob] = []
        for page in range(1, (ctx.max_pages or 2) + 1):
            data = ctx.http.get_json(
                ADZUNA_API.format(page=page),
                params={**self._auth, "what": query, "results_per_page": PAGE_SIZE,
                        "max_days_old": MAX_DAYS_OLD, "sort_by": "date",
                        "content-type": "application/json"},
            )  # fmt: skip
            batch = parse_adzuna(data, query)
            jobs.extend(batch)
            if len(batch) < PAGE_SIZE:
                break
        return jobs


def parse_adzuna(data: dict[str, Any], scope: str | None = None) -> list[RawJob]:
    out: list[RawJob] = []
    for j in data.get("results") or []:
        if not j.get("id") or not j.get("title"):
            continue
        loc = j.get("location") or {}
        area = [a for a in (loc.get("area") or []) if a]
        out.append(RawJob(
            source="adzuna",
            external_id=str(j["id"]),
            url=j.get("redirect_url") or "",
            title=str(j["title"]).strip(),
            company=((j.get("company") or {}).get("display_name") or "").strip(),
            scope=scope,
            location=", ".join(dict.fromkeys(area)) or loc.get("display_name") or None,
            description_text=j.get("description"),
            posted_at=j.get("created"),
            extra={"salary_min": j.get("salary_min"), "salary_max": j.get("salary_max"),
                   "salary_predicted": str(j.get("salary_is_predicted")) == "1",
                   "contract_type": j.get("contract_type"), "contract_time": j.get("contract_time"),
                   "truncated_description": True},
        ))  # fmt: skip
    return out
