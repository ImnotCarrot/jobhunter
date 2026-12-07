"""Workday: JSON de las webs de empleo `{tenant}.{wdN}.myworkdayjobs.com/{site}`.

Verificada el 2026-12-03 (Santander, BBVA, Amadeus) y el 2026-12-05 (Santander, Amadeus).
- Listado: `POST {base}/wday/cxs/{tenant}/{site}/jobs` con
  `{"appliedFacets": {}, "limit": 20, "offset": N, "searchText": "..."}` (máx. 20 por página).
  Detalle: `GET {base}/wday/cxs/{tenant}/{site}{externalPath}` → `jobPostingInfo`
  (descripción HTML, país con código ISO, `remoteType`, `startDate`).
- No es una API documentada: es la que usa la propia web. robots.txt de cada sitio permite
  `/{site}/`. Limita con 429 enseguida (a 3 s ya corta, 2026-12-05): 5 s entre peticiones
  de toda la plataforma, pocas búsquedas, detalle solo de las ofertas nuevas en España,
  remotas o de ubicación ambigua (15 por empresa y ejecución) y
  `min_interval_minutes.workday` (12 h).
- Un 429 no se reintenta y corta la fuente entera en esa ejecución (2026-12-07): reintentar
  solo alarga el bloqueo, y con 4 empresas × 24 peticiones × 4 intentos la recolección
  parecía colgada. Se guarda lo ya traído; el resto, en la próxima ejecución.
- Las empresas grandes publican miles de ofertas en todo el mundo: en vez del listado
  completo se hacen unas pocas búsquedas por palabra; el filtro de relevancia se queda con
  las de España/remoto.

`companies.yaml`: `slug: "{tenant}.{wdN}/{site}"`, p. ej. `"santander.wd3/SantanderCareers"`.
"""

from __future__ import annotations

import re

from jobhunter.sources.ats import ATSSource, CompanyFetch
from jobhunter.sources.base import FetchContext, RawJob, SourceError
from jobhunter.sources.http import RETRY_STATUS, HttpClient, HttpStatusError

# «developer» ya trae «Software Developer Intern» y «Desarrollador/a» suele ir con «developer».
QUERIES = ("developer", "software", "junior")
PAGE = 20
MAX_PAGES_PER_QUERY = 3
MAX_DETAILS_PER_RUN = 15
SLUG = re.compile(r"^(?P<tenant>[\w-]+)\.(?P<wd>wd\d+)/(?P<site>[\w-]+)$")
# Ubicaciones que conviene detallar antes (el tope de detalles se gasta en las útiles).
_SPAIN_HINT = re.compile(
    r"spain|españa|espana|madrid|barcelona|valencia|sevilla|m[aá]laga|bilbao|zaragoza|murcia|"
    r"alicante|boadilla|remot", re.I)  # fmt: skip
# «2 Locations» / vacío: no se sabe dónde es sin el detalle.
_AMBIGUOUS = re.compile(r"^\s*(\d+\s+(locations?|ubicaciones)\s*)?$", re.I)
# 5xx sí se reintenta; 429 no (ver docstring).
_RETRY = RETRY_STATUS - {429}


class WorkdayRateLimited(SourceError):
    """Workday respondió 429: no se le pide nada más en esta ejecución."""


def _rate_limited(exc: SourceError) -> bool:
    return isinstance(exc, HttpStatusError) and exc.status == 429


def worth_detail(location_text: str | None) -> bool:
    """¿Merece la pena pedir el detalle? España/remoto o ubicación ambigua."""
    text = location_text or ""
    return bool(_SPAIN_HINT.search(text) or _AMBIGUOUS.match(text))


def parse_slug(slug: str) -> tuple[str, str, str]:
    """→ (URL base, ruta de la API, site)."""
    m = SLUG.match(slug.strip())
    if not m:
        raise SourceError(f"slug de Workday inválido: {slug!r} (formato «tenant.wdN/site»)")
    base = f"https://{m['tenant']}.{m['wd']}.myworkdayjobs.com"
    return base, f"/wday/cxs/{m['tenant']}/{m['site']}", m["site"]


def external_id(path: str) -> str:
    """Id estable: el final de `externalPath` (…/Backend-Developer_R38609 → R38609)."""
    tail = path.rstrip("/").rsplit("/", 1)[-1]
    return tail.rsplit("_", 1)[-1] if "_" in tail else tail


class WorkdaySource(ATSSource):
    name = "workday"
    complete_listing = False  # búsquedas por palabra, no el listado completo
    _blocked: WorkdayRateLimited | None = None

    def fetch(self, ctx: FetchContext):  # noqa: ANN201  (mismo tipo que ATSSource.fetch)
        self._blocked = None  # cada ejecución empieza de cero
        yield from super().fetch(ctx)

    def _search(self, http: HttpClient, base: str, api: str, text: str) -> list[dict]:
        items: list[dict] = []
        for page in range(MAX_PAGES_PER_QUERY):
            data = http.request("POST", f"{base}{api}/jobs", json_body={
                "appliedFacets": {}, "limit": PAGE, "offset": page * PAGE, "searchText": text,
            }, retry_statuses=_RETRY).json()  # fmt: skip
            batch = data.get("jobPostings") or []
            items.extend(batch)
            if len(batch) < PAGE or len(items) >= int(data.get("total") or 0):
                break
        return items

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        base, api, site = parse_slug(slug)
        if self._blocked:
            raise self._blocked
        listing: dict[str, dict] = {}
        failed: list[SourceError] = []
        for q in QUERIES:
            try:
                found = self._search(http, base, api, q)
            except SourceError as exc:  # p. ej. un 5xx: se sigue con lo que haya
                failed.append(exc)
                if _rate_limited(exc):
                    self._block(exc)
                    break
                continue
            for it in found:
                path = it.get("externalPath")
                if path and external_id(path) not in listing:
                    listing[external_id(path)] = it
        if failed and not listing:
            raise failed[0]
        known = ctx.known_ids if ctx else set()
        todo = sorted((k for k in listing
                       if k not in known and worth_detail(listing[k].get("locationsText"))),
                      key=lambda k: not _SPAIN_HINT.search(listing[k].get("locationsText") or ""))
        details: dict[str, dict] = {}
        for jid in [] if self._blocked else todo[:MAX_DETAILS_PER_RUN]:
            try:
                details[jid] = http.get_json(f"{base}{api}{listing[jid]['externalPath']}",
                                             retry_statuses=_RETRY)  # fmt: skip
            except SourceError as exc:
                if _rate_limited(exc):
                    self._block(exc)
                    break
                continue  # se reintenta en la próxima recolección
        return parse(listing, details, slug, company_name, base, site)

    def _block(self, exc: SourceError) -> None:
        self._blocked = WorkdayRateLimited(
            f"Workday limita las peticiones (429): se deja para la próxima ejecución ({exc})")

    def probe(self, http: HttpClient, slug: str) -> CompanyFetch:
        base, api, site = parse_slug(slug)
        items = {external_id(i["externalPath"]): i
                 for i in self._search(http, base, api, "") if i.get("externalPath")}  # fmt: skip
        return parse(items, {}, slug, slug, base, site)


def parse(
    listing: dict[str, dict], details: dict[str, dict], slug: str, company_name: str,
    base: str, site: str,
) -> CompanyFetch:
    jobs: list[RawJob] = []
    for jid, it in listing.items():
        info = (details.get(jid) or {}).get("jobPostingInfo") or {}
        req_loc = info.get("jobRequisitionLocation") or {}
        country = (req_loc.get("country") or info.get("country") or {})
        cc = (country.get("alpha2Code") or "").upper() or None
        loc = info.get("location") or it.get("locationsText") or None
        if loc and country.get("descriptor") and country["descriptor"] not in loc:
            loc = f"{loc}, {country['descriptor']}"
        jobs.append(RawJob(
            source="workday",
            external_id=jid,
            url=info.get("externalUrl") or f"{base}/{site}{it['externalPath']}",
            title=(info.get("title") or it.get("title") or "").strip(),
            company=company_name,
            scope=slug,
            location=loc,
            remote_hint=info.get("remoteType") or None,
            country_code=cc,
            description_html=info.get("jobDescription") or None,
            posted_at=info.get("startDate") or None,
            extra={"time_type": info.get("timeType"), "req_id": info.get("jobReqId"),
                   "posted_text": it.get("postedOn")},
        ))  # fmt: skip
    return CompanyFetch(jobs=jobs, api_company_name=None, complete=False)
