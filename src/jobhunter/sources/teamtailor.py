"""Teamtailor RSS (público): {company}.teamtailor.com/jobs.rss. Verificada 2026-12-03.

El feed entrega 100 ofertas por defecto y admite `per_page` / `offset`. Muchas empresas
usan dominio propio (jobs.empresa.com): el subdominio de teamtailor.com redirige solo.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob, SourceError
from jobhunter.sources.http import HttpClient

API = "https://{slug}.teamtailor.com/jobs.rss"
PAGE = 100
MAX_PAGES = 10
NS = {"tt": "https://teamtailor.com/locations"}
_REMOTE = {"fully": "remote", "hybrid": "hybrid", "onsite": "onsite"}


class TeamtailorSource(ATSSource):
    name = "teamtailor"

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        jobs: list[RawJob] = []
        api_name = None
        complete = False
        for page in range(MAX_PAGES):
            resp = http.get(API.format(slug=slug), params={"per_page": PAGE, "offset": page * PAGE})
            res = parse(resp.content, slug, company_name)
            api_name = api_name or res.api_company_name
            jobs.extend(res.jobs)
            if len(res.jobs) < PAGE:
                complete = True
                break
        return CompanyFetch(jobs=jobs, api_company_name=api_name, complete=complete)


def _t(el: ET.Element, path: str) -> str | None:
    found = el.find(path, NS)
    return found.text.strip() if found is not None and found.text and found.text.strip() else None


def _date(value: str | None):  # noqa: ANN202
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except ValueError:
        return None


def parse(xml: bytes, slug: str, company_name: str) -> CompanyFetch:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise SourceError(f"RSS de Teamtailor inválido ({slug})") from exc
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise SourceError(f"respuesta inesperada de Teamtailor ({slug}): <{root.tag}>")
    jobs: list[RawJob] = []
    for item in channel.findall("item"):
        link = _t(item, "link")
        guid = _t(item, "guid") or link
        if not guid or not link:
            continue
        places: list[str] = []
        countries: set[str] = set()
        for loc in item.findall("tt:locations/tt:location", NS):
            city = _t(loc, "tt:city") or _t(loc, "tt:name")
            country = _t(loc, "tt:country")
            place = ", ".join(filter(None, [city, country]))
            if place and place not in places:
                places.append(place)
            if country:
                countries.add(country.lower())
        jobs.append(RawJob(
            source="teamtailor",
            external_id=guid,
            url=link,
            title=_t(item, "title") or "",
            company=company_name,
            scope=slug,
            location=" / ".join(places) or None,
            remote_hint=_REMOTE.get(_t(item, "remoteStatus") or ""),
            country_code="ES" if countries == {"spain"} else None,
            description_html=_t(item, "description"),
            posted_at=_date(_t(item, "pubDate")),
            extra={"department": _t(item, "tt:department")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs, api_company_name=_t(channel, "title"))
