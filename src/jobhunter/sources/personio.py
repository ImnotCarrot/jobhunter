"""Personio XML feed (público): {company}.jobs.personio.de/xml. Verificada 2026-11-30."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob, SourceError
from jobhunter.sources.http import HttpClient

API = "https://{slug}.jobs.personio.de/xml"
JOB_URL = "https://{slug}.jobs.personio.de/job/{id}"


class PersonioSource(ATSSource):
    name = "personio"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        resp = http.get(API.format(slug=slug))
        return parse(resp.content, slug, company_name)


def _t(el: ET.Element, tag: str) -> str | None:
    found = el.find(tag)
    return found.text.strip() if found is not None and found.text else None


def parse(xml: bytes, slug: str, company_name: str) -> CompanyFetch:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise SourceError(f"XML de Personio inválido ({slug})") from exc
    if root.tag != "workzag-jobs":
        raise SourceError(f"respuesta inesperada de Personio ({slug}): <{root.tag}>")
    jobs: list[RawJob] = []
    api_name = None
    for pos in root.findall("position"):
        pid = _t(pos, "id")
        if not pid:
            continue
        api_name = api_name or _t(pos, "subcompany")
        offices = [_t(pos, "office")] + [
            o.text.strip() for o in pos.findall("additionalOffices/office") if o.text
        ]
        sections = []
        for jd in pos.findall("jobDescriptions/jobDescription"):
            name, value = _t(jd, "name"), _t(jd, "value")
            if value:
                sections.append(f"<h3>{name or ''}</h3>{value}")
        jobs.append(RawJob(
            source="personio",
            external_id=pid,
            url=JOB_URL.format(slug=slug, id=pid),
            title=_t(pos, "name") or "",
            company=company_name,
            scope=slug,
            location=" / ".join(filter(None, offices)) or None,
            description_html="\n".join(sections) or None,
            posted_at=_t(pos, "createdAt"),
            extra={"seniority_hint": _t(pos, "seniority"), "keywords": _t(pos, "keywords")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs, api_company_name=api_name)
