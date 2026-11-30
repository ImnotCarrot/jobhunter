"""SmartRecruiters Posting API (pública): api.smartrecruiters.com/v1/companies/{id}/postings.

Verificada 2026-11-30. El listado no trae descripción: se pide el detalle
(`/postings/{id}`) solo de las ofertas que aún no tenemos, con un tope por ejecución.
"""

from __future__ import annotations

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob
from jobhunter.sources.http import HttpClient

API = "https://api.smartrecruiters.com/v1/companies/{slug}/postings"
PAGE = 100
MAX_PAGES = 10
MAX_DETAILS_PER_RUN = 60
SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")


class SmartRecruitersSource(ATSSource):
    name = "smartrecruiters"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        items: list[dict] = []
        total = 0
        for page in range(MAX_PAGES):
            data = http.get_json(
                API.format(slug=slug), params={"limit": PAGE, "offset": page * PAGE}
            )
            total = int(data.get("totalFound") or 0)
            batch = data.get("content") or []
            items.extend(batch)
            if not batch or len(items) >= total:
                break
        known = ctx.known_ids if ctx else set()
        details: dict[str, dict] = {}
        for it in items:
            if len(details) >= MAX_DETAILS_PER_RUN:
                break
            pid = str(it["id"])
            if pid not in known:
                details[pid] = http.get_json(f"{API.format(slug=slug)}/{pid}")
        res = parse(items, details, slug, company_name)
        res.complete = len(items) >= total
        return res

    def probe(self, http: HttpClient, slug: str) -> CompanyFetch:
        data = http.get_json(API.format(slug=slug), params={"limit": PAGE, "offset": 0})
        res = parse(data.get("content") or [], {}, slug, slug)
        res.complete = len(res.jobs) >= int(data.get("totalFound") or 0)
        return res


def parse(
    items: list[dict], details: dict[str, dict], slug: str, company_name: str
) -> CompanyFetch:
    jobs: list[RawJob] = []
    api_name = None
    for it in items:
        pid = str(it["id"])
        api_name = api_name or (it.get("company") or {}).get("name")
        loc = it.get("location") or {}
        if loc.get("remote"):
            hint = "remote"
        elif loc.get("hybrid"):
            hint = "hybrid"
        else:
            hint = None
        det = details.get(pid) or {}
        secs = ((det.get("jobAd") or {}).get("sections")) or {}
        html_parts = [
            f"<h3>{secs[k].get('title', '')}</h3>{secs[k].get('text', '')}"
            for k in SECTIONS if isinstance(secs.get(k), dict) and secs[k].get("text")
        ]  # fmt: skip
        url = det.get("postingUrl") or f"https://jobs.smartrecruiters.com/{slug}/{pid}"
        jobs.append(RawJob(
            source="smartrecruiters",
            external_id=pid,
            url=url,
            title=(it.get("name") or "").strip(),
            company=company_name,
            scope=slug,
            location=loc.get("fullLocation") or ", ".join(
                filter(None, [loc.get("city"), loc.get("country")])) or None,
            remote_hint=hint,
            country_code=(loc.get("country") or "").upper() or None,
            description_html="\n".join(html_parts) or None,
            posted_at=it.get("releasedDate"),
            extra={"seniority_hint": (it.get("experienceLevel") or {}).get("id")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs, api_company_name=api_name)
