"""Lever Postings API (pública): api.lever.co/v0/postings/{company}?mode=json.

Verificada 2026-11-30.
"""

from __future__ import annotations

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob
from jobhunter.sources.http import HttpClient

API = "https://api.lever.co/v0/postings/{slug}"


class LeverSource(ATSSource):
    name = "lever"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        data = http.get_json(API.format(slug=slug), params={"mode": "json"})
        return parse(data, slug, company_name)


def parse(data: list, slug: str, company_name: str) -> CompanyFetch:
    jobs: list[RawJob] = []
    for j in data or []:
        cats = j.get("categories") or {}
        locs = cats.get("allLocations") or ([cats["location"]] if cats.get("location") else [])
        parts = [j.get("description") or ""]
        for lst in j.get("lists") or []:
            parts.append(f"<h3>{lst.get('text', '')}</h3><ul>{lst.get('content', '')}</ul>")
        parts.append(j.get("additional") or "")
        jobs.append(RawJob(
            source="lever",
            external_id=str(j["id"]),
            url=j.get("hostedUrl") or "",
            title=(j.get("text") or "").strip(),
            company=company_name,
            scope=slug,
            location=" / ".join(locs) or None,
            remote_hint=j.get("workplaceType"),
            country_code=j.get("country"),
            description_html="\n".join(p for p in parts if p) or None,
            posted_at=j.get("createdAt"),
            extra={"commitment": cats.get("commitment")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs)
