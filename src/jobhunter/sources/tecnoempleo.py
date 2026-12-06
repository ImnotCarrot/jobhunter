"""Tecnoempleo: RSS público de últimas ofertas (`/alertas-empleo-rss.php`).

Excepción personal a las reglas del proyecto (decisión del usuario, 2026-12-05): su robots.txt
veta esa ruta para los rastreadores, pero es un feed RSS pensado para lectores de feeds y se
lee como lo haría uno: una petición cada `min_interval_minutes` (6 h por defecto), sin páginas
HTML ni fichas. Uso exclusivamente personal y local; se guarda la URL original.

**Sin verificar todavía con una petición real** (la sesión que lo escribió no pudo leer el
feed): el parser es RSS 2.0 genérico y reconoce los formatos de título más comunes. Antes de
activarlo, guardar una respuesta real en `tests/fixtures/sources/tecnoempleo.xml` y ajustar.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from jobhunter.sources.base import FetchContext, RawJob, SourceError
from jobhunter.sources.boards import _Board

RSS_URL = "https://www.tecnoempleo.com/alertas-empleo-rss.php"
_NS = {"dc": "http://purl.org/dc/elements/1.1/"}
# Id estable de la oferta en la URL (…/puesto/rf-1a2b3c4d…) o, si no, la URL entera.
_ID = re.compile(r"/rf-([0-9a-f]+)", re.I)


class TecnoempleoSource(_Board):
    name = "tecnoempleo"
    scope = "rss"

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        return parse(ctx.http.get(RSS_URL).content), False


def _text(item: ET.Element, tag: str) -> str:
    el = item.find(tag, _NS)
    return (el.text or "").strip() if el is not None and el.text else ""


def _date(value: str) -> str | None:
    try:
        return parsedate_to_datetime(value).isoformat() if value else None
    except (TypeError, ValueError):
        return None


def split_title(raw: str) -> tuple[str, str]:
    """(puesto, empresa) de títulos «Puesto - Empresa», «Puesto en Empresa» o solo «Puesto»."""
    for sep in (" - ", " | ", " – "):
        if sep in raw:
            title, _, company = raw.rpartition(sep)
            return title.strip(), company.strip()
    m = re.match(r"(.+?)\s+en\s+([A-ZÁÉÍÓÚÑ0-9].+)$", raw)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return raw.strip(), ""


def parse(xml: bytes) -> list[RawJob]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise SourceError("RSS de Tecnoempleo inválido") from exc
    out: list[RawJob] = []
    for item in root.iter("item"):
        link, raw_title = _text(item, "link"), _text(item, "title")
        if not (link and raw_title):
            continue
        title, company = split_title(raw_title)
        company = _text(item, "dc:creator") or _text(item, "author") or company
        m = _ID.search(link)
        out.append(RawJob(
            source="tecnoempleo",
            external_id=m.group(1) if m else (_text(item, "guid") or link),
            url=link,
            title=title,
            company=company,
            scope="rss",
            location=_text(item, "category") or None,
            description_html=_text(item, "description") or None,
            posted_at=_date(_text(item, "pubDate")),
        ))  # fmt: skip
    return out
