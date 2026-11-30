"""Workable widget API (pública): apply.workable.com/api/v1/widget/accounts/{account}?details=true.

Verificada 2026-11-30 (robots.txt de apply.workable.com sin Disallow).
"""

from __future__ import annotations

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob
from jobhunter.sources.http import HttpClient

API = "https://apply.workable.com/api/v1/widget/accounts/{slug}"


class WorkableSource(ATSSource):
    name = "workable"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        data = http.get_json(API.format(slug=slug), params={"details": "true"})
        return parse(data, slug, company_name)


def parse(data: dict, slug: str, company_name: str) -> CompanyFetch:
    jobs: list[RawJob] = []
    for j in data.get("jobs") or []:
        locs = []
        for loc in j.get("locations") or [{"city": j.get("city"), "country": j.get("country")}]:
            if loc.get("hidden"):
                continue
            locs.append(", ".join(filter(None, [loc.get("city"), loc.get("country")])))
        codes = [c for loc in j.get("locations") or [] if (c := loc.get("countryCode"))]
        jobs.append(RawJob(
            source="workable",
            external_id=str(j.get("shortcode") or j.get("id")),
            url=j.get("url") or j.get("shortlink") or "",
            title=(j.get("title") or "").strip(),
            company=company_name,
            scope=slug,
            location=" / ".join(filter(None, locs)) or None,
            remote_hint=True if j.get("telecommuting") else None,
            country_code=codes[0] if len(codes) == 1 else None,
            description_html=j.get("description"),
            posted_at=j.get("published_on") or j.get("created_at"),
            extra={"seniority_hint": j.get("experience") or None},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs, api_company_name=data.get("name"))
