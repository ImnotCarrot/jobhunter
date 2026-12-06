"""EURES (portal europeo de empleo): ofertas de los servicios públicos de empleo (SEPE y
autonómicos) y de empresas EURES. Verificada el 2026-12-05 con peticiones reales.

- `POST https://europa.eu/eures/api/jv-searchengine/public/jv-search/search` con un JSON de
  búsqueda; sin clave ni sesión (es la misma búsqueda que usa la web). robots.txt de
  europa.eu no veta `/eures/`. Documentación comunitaria: github.com/rorar/EURES-API-Documentation.
- La búsqueda por palabra en todo el texto mete mucho ruido (enfermería, docentes…): se busca
  solo en el título (`specificSearchCode: TITLE`), con varias palabras, último mes.
- El listado ya trae título, descripción y región NUTS: no hace falta pedir el detalle.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, SourceError, describe_error

SEARCH_API = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"
# Enlace a la ficha en el portal (aplicación web; el id es el del listado).
PORTAL_URL = "https://europa.eu/eures/portal/jv-se/jv-details/{id}?lang=es"
KEYWORDS = ("programador", "desarrollador", "developer", "software", "informático",
            "aplicaciones", "web", "junior")  # fmt: skip
PAGE_SIZE = 50
DEFAULT_PAGES = 2

# Regiones NUTS 2 de España (los códigos llegan como ES523, ES62…).
NUTS_ES = {
    "ES11": "Galicia", "ES12": "Asturias", "ES13": "Cantabria", "ES21": "País Vasco",
    "ES22": "Navarra", "ES23": "La Rioja", "ES24": "Aragón", "ES30": "Comunidad de Madrid",
    "ES41": "Castilla y León", "ES42": "Castilla-La Mancha", "ES43": "Extremadura",
    "ES51": "Cataluña", "ES52": "Comunitat Valenciana", "ES53": "Illes Balears",
    "ES61": "Andalucía", "ES62": "Región de Murcia", "ES63": "Ceuta", "ES64": "Melilla",
    "ES70": "Canarias",
}  # fmt: skip
# Provincias/islas (NUTS 3, versión 2016): afinan la ubicación (y la relevancia por ciudad) y
# evitan que dos ofertas públicas con el mismo título en la misma comunidad se tomen por
# duplicadas (las oficinas públicas no suelen dar el nombre de la empresa).
NUTS3_ES = {
    "ES111": "A Coruña", "ES112": "Lugo", "ES113": "Ourense", "ES114": "Pontevedra",
    "ES120": "Asturias", "ES130": "Cantabria", "ES211": "Álava", "ES212": "Gipuzkoa",
    "ES213": "Bizkaia", "ES220": "Navarra", "ES230": "La Rioja", "ES241": "Huesca",
    "ES242": "Teruel", "ES243": "Zaragoza", "ES300": "Madrid", "ES411": "Ávila",
    "ES412": "Burgos", "ES413": "León", "ES414": "Palencia", "ES415": "Salamanca",
    "ES416": "Segovia", "ES417": "Soria", "ES418": "Valladolid", "ES419": "Zamora",
    "ES421": "Albacete", "ES422": "Ciudad Real", "ES423": "Cuenca", "ES424": "Guadalajara",
    "ES425": "Toledo", "ES431": "Badajoz", "ES432": "Cáceres", "ES511": "Barcelona",
    "ES512": "Girona", "ES513": "Lleida", "ES514": "Tarragona", "ES521": "Alicante",
    "ES522": "Castellón", "ES523": "Valencia", "ES531": "Eivissa y Formentera",
    "ES532": "Mallorca", "ES533": "Menorca", "ES611": "Almería", "ES612": "Cádiz",
    "ES613": "Córdoba", "ES614": "Granada", "ES615": "Huelva", "ES616": "Jaén",
    "ES617": "Málaga", "ES618": "Sevilla", "ES620": "Murcia", "ES630": "Ceuta",
    "ES640": "Melilla", "ES703": "El Hierro", "ES704": "Fuerteventura", "ES705": "Gran Canaria",
    "ES706": "La Gomera", "ES707": "La Palma", "ES708": "Lanzarote", "ES709": "Tenerife",
}  # fmt: skip


def search_body(keyword: str, page: int, country: str = "es") -> dict[str, Any]:
    return {
        "resultsPerPage": PAGE_SIZE, "page": page, "sortSearch": "MOST_RECENT",
        "keywords": [{"keyword": keyword, "specificSearchCode": "TITLE"}],
        "publicationPeriod": "LAST_MONTH", "occupationUris": [], "skillUris": [],
        "requiredExperienceCodes": [], "positionScheduleCodes": [], "sectorCodes": [],
        "educationAndQualificationLevelCodes": [], "positionOfferingCodes": [],
        "locationCodes": [country], "euresFlagCodes": [], "otherBenefitsCodes": [],
        "requiredLanguages": [], "minNumberPost": None, "sessionId": "jobhunter",
    }  # fmt: skip


class EuresSource:
    name = "eures"
    complete_listing = False  # búsquedas por palabra: no es el listado completo

    def fetch(self, ctx: FetchContext) -> Iterator[ScopeResult]:
        for kw in KEYWORDS:
            try:
                yield ScopeResult(scope=kw, jobs=self._search(ctx, kw), complete=False)
            except Exception as exc:  # noqa: BLE001 - una consulta rota no para las demás
                yield ScopeResult(scope=kw, error=describe_error(exc))

    def _search(self, ctx: FetchContext, keyword: str) -> list[RawJob]:
        jobs: list[RawJob] = []
        for page in range(1, (ctx.max_pages or DEFAULT_PAGES) + 1):
            data = ctx.http.request("POST", SEARCH_API, json_body=search_body(keyword, page)).json()
            batch = parse(data, keyword)
            jobs.extend(batch)
            if page * PAGE_SIZE >= int(data.get("numberRecords") or 0) or not batch:
                break
        return jobs


def _location(loc_map: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """(texto de ubicación, código de país) a partir de `locationMap` ({"ES": ["ES523"]})."""
    for country, regions in (loc_map or {}).items():
        names: list[str] = []
        for code in regions or []:
            c = str(code or "").upper()
            for name in (NUTS3_ES.get(c[:5]), NUTS_ES.get(c[:4])):
                if name and name not in names:
                    names.append(name)
        cc = str(country).upper()
        if cc == "ES":
            return (", ".join(names) + ", España") if names else "España", "ES"
        return cc, cc
    return None, None


def parse(data: dict[str, Any], keyword: str = "") -> list[RawJob]:
    if not isinstance(data, dict) or "jvs" not in data:
        raise SourceError("respuesta de EURES sin `jvs`")
    out: list[RawJob] = []
    for jv in data.get("jvs") or []:
        jid, title = jv.get("id"), (jv.get("title") or "").strip()
        if not (jid and title):
            continue
        location, cc = _location(jv.get("locationMap"))
        employer = (jv.get("employer") or {}).get("name") if jv.get("employer") else None
        out.append(RawJob(
            source="eures",
            external_id=str(jid),
            url=PORTAL_URL.format(id=jid),
            title=title,
            # Las oficinas públicas no suelen publicar la empresa.
            company=(employer or "").strip() or "Oferta de empleo público (EURES)",
            scope=keyword or None,
            location=location,
            country_code=cc,
            description_html=jv.get("description") or None,
            posted_at=jv.get("creationDate"),  # epoch en ms
            extra={
                # Sin empresa no se puede deduplicar por empresa/título/ubicación.
                "dedup": None if employer else "url_only",
                "positions": jv.get("numberOfPosts"),
                "offering": jv.get("positionOfferingCode"),
                "schedule": jv.get("positionScheduleCodes") or None,
                "languages": jv.get("availableLanguages") or None,
            },
        ))  # fmt: skip
    return out
