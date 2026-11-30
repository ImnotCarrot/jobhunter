"""Ashby Job Postings API (pública y documentada): api.ashbyhq.com/posting-api/job-board/{board}.

Verificada 2026-11-30.
"""

from __future__ import annotations

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob
from jobhunter.sources.http import HttpClient

API = "https://api.ashbyhq.com/posting-api/job-board/{slug}"


class AshbySource(ATSSource):
    name = "ashby"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        data = http.get_json(API.format(slug=slug))
        return parse(data, slug, company_name)


def parse(data: dict, slug: str, company_name: str) -> CompanyFetch:
    jobs: list[RawJob] = []
    for j in data.get("jobs") or []:
        if j.get("isListed") is False:
            continue
        locs = [j.get("location")] + [
            s.get("location") for s in j.get("secondaryLocations") or [] if isinstance(s, dict)
        ]
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        # workplaceType (OnSite/Hybrid/Remote) es más fiable que isRemote.
        hint = j.get("workplaceType") or ("remote" if j.get("isRemote") else None)
        jobs.append(RawJob(
            source="ashby",
            external_id=str(j["id"]),
            url=j.get("jobUrl") or "",
            title=(j.get("title") or "").strip(),
            company=company_name,
            scope=slug,
            location=" / ".join(filter(None, locs)) or None,
            remote_hint=hint,
            country_code=None,
            description_html=j.get("descriptionHtml"),
            description_text=None if j.get("descriptionHtml") else j.get("descriptionPlain"),
            posted_at=j.get("publishedAt"),
            extra={"country": addr.get("addressCountry"), "employment": j.get("employmentType")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs)
