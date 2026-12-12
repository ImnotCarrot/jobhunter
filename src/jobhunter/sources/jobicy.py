"""Jobicy: tablero remoto con API pública sin clave. Verificado el 2026-12-01.

Condiciones: citar a Jobicy con enlace directo y que «aplicar» lleve a la URL original. Solo se
guarda la URL original de la oferta y la fuente; no se redistribuye nada.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, SourceError, describe_error

JOBICY_API = "https://jobicy.com/api/jobs"

_LEVEL = {"entry-level, junior": "entry-level", "senior": "senior", "director": "director"}


class JobicySource:
    name = "jobicy"
    complete_listing = False
    # `geo=spain` incluye ofertas abiertas a España; `anywhere`, las de cualquier país.
    scopes = ("spain", "anywhere")

    def fetch(self, ctx: FetchContext) -> Iterator[ScopeResult]:
        """Una consulta por scope; un fallo en una no tumba la otra."""
        for scope in self.scopes:
            try:
                data = ctx.http.get_json(
                    JOBICY_API, params={"count": 100, "geo": scope, "industry": "dev"}
                )
                yield ScopeResult(scope=scope, jobs=parse_jobicy(data, scope), complete=False)
            except Exception as exc:  # noqa: BLE001
                yield ScopeResult(scope=scope, error=describe_error(exc))


def parse_jobicy(data: dict[str, Any], scope: str = "spain") -> list[RawJob]:
    if data.get("success") is False:
        raise SourceError("Jobicy respondió success=false")
    out: list[RawJob] = []
    for j in data.get("jobs") or []:
        if not (j.get("id") and j.get("url") and j.get("jobTitle")):
            continue
        geo = re.sub(r"\s{2,}", " ", j.get("jobGeo") or "").strip()
        out.append(RawJob(
            source="jobicy",
            external_id=str(j["id"]),
            url=j["url"],
            title=j["jobTitle"].strip(),
            company=(j.get("companyName") or "").strip(),
            scope=scope,
            location=geo or None,
            remote_hint="remote",
            description_html=j.get("jobDescription") or j.get("jobExcerpt"),
            posted_at=j.get("pubDate"),
            extra={
                "seniority_hint": _LEVEL.get((j.get("jobLevel") or "").strip().lower()),
                "job_level": j.get("jobLevel"),
                "salary_min": j.get("salaryMin"), "salary_max": j.get("salaryMax"),
                "salary_currency": j.get("salaryCurrency"),
            },
        ))  # fmt: skip
    return out
