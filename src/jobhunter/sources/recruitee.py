"""Recruitee careers API (pública): {company}.recruitee.com/api/offers/. Verificada 2026-11-30."""

from __future__ import annotations

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob
from jobhunter.sources.http import HttpClient

API = "https://{slug}.recruitee.com/api/offers/"


class RecruiteeSource(ATSSource):
    name = "recruitee"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        data = http.get_json(API.format(slug=slug))
        return parse(data, slug, company_name)


def parse(data: dict, slug: str, company_name: str) -> CompanyFetch:
    jobs: list[RawJob] = []
    api_name = None
    for j in data.get("offers") or []:
        if j.get("status") not in (None, "published"):
            continue
        api_name = api_name or j.get("company_name")
        if j.get("remote"):
            hint = "remote"
        elif j.get("hybrid"):
            hint = "hybrid"
        elif j.get("on_site"):
            hint = "onsite"
        else:
            hint = None
        desc = "\n".join(filter(None, [j.get("description"), j.get("requirements")]))
        jobs.append(RawJob(
            source="recruitee",
            external_id=str(j["id"]),
            url=j.get("careers_url") or "",
            title=(j.get("title") or "").strip(),
            company=company_name,
            scope=slug,
            location=j.get("location") or j.get("city"),
            remote_hint=hint,
            country_code=j.get("country_code"),
            description_html=desc or None,
            posted_at=j.get("published_at") or j.get("created_at"),
            extra={"seniority_hint": j.get("experience_code")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs, api_company_name=api_name)
