"""Greenhouse Job Board API (pública, solo GET): boards-api.greenhouse.io/v1/boards/{token}/jobs.

Verificada 2026-11-30. `content=true` incluye la descripción, que llega HTML-escapada.
"""

from __future__ import annotations

import html

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob
from jobhunter.sources.http import HttpClient

API = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"


class GreenhouseSource(ATSSource):
    name = "greenhouse"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        data = http.get_json(API.format(slug=slug), params={"content": "true"})
        return parse(data, slug, company_name)


def parse(data: dict, slug: str, company_name: str) -> CompanyFetch:
    jobs: list[RawJob] = []
    api_name = None
    for j in data.get("jobs") or []:
        api_name = api_name or j.get("company_name")
        offices = [o.get("location") or o.get("name") for o in j.get("offices") or []]
        location = (j.get("location") or {}).get("name") or ", ".join(filter(None, offices))
        content = j.get("content") or ""
        jobs.append(RawJob(
            source="greenhouse",
            external_id=str(j["id"]),
            url=j.get("absolute_url") or "",
            title=(j.get("title") or "").strip(),
            company=company_name,
            scope=slug,
            location=location or None,
            description_html=html.unescape(content) if content else None,
            posted_at=j.get("first_published") or j.get("updated_at"),
            extra={"language": j.get("language")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs, api_company_name=api_name)
