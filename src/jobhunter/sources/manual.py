"""Fuente Manual: una URL o el texto de una oferta que pego yo.

Con URL solo se descarga si el sitio no está excluido (LinkedIn, Indeed, Glassdoor…) y
robots.txt lo permite. Se usa primero el JSON-LD `JobPosting` (schema.org) que publican
muchas webs de empleo; si no hay, el texto principal de la página. Si no se puede
extraer de forma legítima, se pide el texto (`ManualNeedsText`).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import urlsplit

from jobhunter.pipeline.dedup import canonical_url
from jobhunter.pipeline.normalize import clean_text, html_to_text
from jobhunter.sources.base import RawJob, SourceError
from jobhunter.sources.http import HttpClient

# Jooble: su API es legítima, pero robots.txt prohíbe las fichas (`/desc/`, `?ckey=`).
BLOCKED_DOMAINS = ("linkedin.com", "indeed.", "glassdoor.", "infojobs.net", "jooble.org")
# Sitios cuyas fichas abro y copio yo a mano: la app no teclea en ellas (Ctrl+A/C/W).
# Tecnoempleo: decisión del usuario (2026-12-07); su robots.txt ya vetaba el RSS.
MANUAL_COPY_DOMAINS = (*BLOCKED_DOMAINS, "tecnoempleo.com")
MIN_TEXT_CHARS = 300


class ManualNeedsText(SourceError):
    """No se puede (o no se debe) extraer la oferta de la URL: hay que pegar el texto."""


def _id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def from_text(
    text: str, *, url: str | None = None, title: str | None = None, company: str | None = None
) -> RawJob:
    body = clean_text(text)
    if len(body) < 40:
        raise SourceError("el texto de la oferta está vacío o es demasiado corto")
    first = next((ln.strip("#*• ").strip() for ln in body.splitlines() if ln.strip()), "")
    key = canonical_url(url) if url else re.sub(r"\s+", " ", body.lower())
    return RawJob(
        source="manual",
        external_id=_id(key or body),
        url=url or "manual:" + _id(body)[:12],
        title=(title or first)[:200],
        company=company or "(sin empresa)",
        scope=None,
        description_text=body,
    )


def is_blocked(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(d in host for d in BLOCKED_DOMAINS)


def allows_autocapture(url: str) -> bool:
    """¿Puede la app abrir la ficha en mi navegador y copiarla sola?"""
    host = (urlsplit(url).hostname or "").lower()
    return bool(host) and not any(d in host for d in MANUAL_COPY_DOMAINS)


def _iter_ld(obj: Any):
    if isinstance(obj, list):
        for o in obj:
            yield from _iter_ld(o)
    elif isinstance(obj, dict):
        yield obj
        if "@graph" in obj:
            yield from _iter_ld(obj["@graph"])


def find_job_posting(html: str) -> dict | None:
    for m in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.I | re.S
    ):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        for o in _iter_ld(data):
            t = o.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                return o
    return None


def _ld_location(jp: dict) -> tuple[str | None, str | None]:
    locs = jp.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    names, country = [], None
    for loc in locs:
        addr = (loc or {}).get("address") or {}
        if isinstance(addr, str):
            names.append(addr)
            continue
        c = addr.get("addressCountry")
        c = c.get("name") if isinstance(c, dict) else c
        country = country or c
        names.append(", ".join(filter(None, [addr.get("addressLocality"), c])))
    return " / ".join(filter(None, names)) or None, country


def from_url(
    http: HttpClient, url: str, *, title: str | None = None, company: str | None = None
) -> RawJob:
    if is_blocked(url):
        raise ManualNeedsText(
            f"{urlsplit(url).hostname} no permite la extracción automática (términos de uso). "
            "Copia el texto de la oferta y usa --text (o '-' para pegarlo por stdin)."
        )
    if not http.robots_allowed(url):
        raise ManualNeedsText(
            "robots.txt de ese sitio no permite leer la página. Pega el texto con --text."
        )
    resp = http.get(url, conditional=False)
    page = resp.text
    jp = find_job_posting(page)
    if jp:
        org = jp.get("hiringOrganization") or {}
        org_name = org.get("name") if isinstance(org, dict) else str(org)
        location, country = _ld_location(jp)
        remote = "remote" if str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE" else None
        desc = jp.get("description") or ""
        if len(html_to_text(desc)) >= 40:
            return RawJob(
                source="manual",
                external_id=_id(canonical_url(url) or url),
                url=url,
                title=title or str(jp.get("title") or "").strip(),
                company=company or (org_name or "(sin empresa)"),
                location=location,
                remote_hint=remote,
                country_code=country if country and len(country) == 2 else None,
                description_html=desc,
                posted_at=jp.get("datePosted"),
                extra={"extracted": "json-ld"},
            )
    main = re.search(r"<(main|article)\b.*?>(.*?)</\1>", page, re.I | re.S)
    text = html_to_text(main.group(2) if main else page)
    if len(text) < MIN_TEXT_CHARS:
        raise ManualNeedsText(
            "no he podido extraer el texto de la oferta de esa página (¿se carga con "
            "JavaScript o requiere sesión?). Pega el texto con --text."
        )
    page_title = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    raw = from_text(text, url=url, title=title or (
        html_to_text(page_title.group(1)) if page_title else None), company=company)  # fmt: skip
    raw.extra["extracted"] = "html"
    return raw
