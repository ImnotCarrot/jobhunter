"""Tableros con API/RSS pública sin clave (Fase 8): Get on Board, Jobicy, Working Nomads y
We Work Remotely. Verificados el 2026-12-01 con peticiones reales (ver docs/JOB_SOURCES.md).

Condiciones (resumen):
- Get on Board: API pública v0; robots.txt permite `*` (veta a algunos rastreadores concretos).
  Uso personal y local, con la URL original de cada oferta.
- Jobicy: exige citar a Jobicy con enlace directo y que «aplicar» lleve a la URL original.
- Working Nomads: feed JSON público, robots.txt sin restricciones.
- We Work Remotely: RSS público de categoría; robots.txt permite todo salvo zonas privadas.
Solo se guarda la URL original de la oferta y la fuente; no se redistribuye nada.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, SourceError, describe_error
from jobhunter.sources.boards import _Board

GETONBOARD_API = "https://www.getonbrd.com/api/v0/categories/programming/jobs"
JOBICY_API = "https://jobicy.com/api/jobs"
WORKINGNOMADS_API = "https://www.workingnomads.com/api/exposed_jobs/"
WWR_RSS = "https://weworkremotely.com/categories/remote-programming-jobs.rss"


class _MultiScopeBoard(_Board):
    """Varias consultas (scopes) de un mismo tablero; un fallo en una no tumba las demás."""

    scopes: tuple[str, ...] = ()

    def fetch(self, ctx: FetchContext):  # type: ignore[override]  # noqa: ANN201
        for scope in self.scopes:
            try:
                yield ScopeResult(scope=scope, jobs=self._fetch_scope(ctx, scope), complete=False)
            except Exception as exc:  # noqa: BLE001
                yield ScopeResult(scope=scope, error=describe_error(exc))

    def _fetch_scope(self, ctx: FetchContext, scope: str) -> list[RawJob]:
        raise NotImplementedError


# --------------------------------------------------------------------------- Get on Board

_GOB_LEVEL = (("junior", "entry-level"), ("sin experiencia", "entry-level"),
              ("semi", "experienced"), ("senior", "senior"), ("expert", "senior"))  # fmt: skip


def _gob_level(name: str | None) -> str | None:
    n = (name or "").strip().lower()
    return next((hint for key, hint in _GOB_LEVEL if key in n), None)


class GetOnBoardSource(_Board):
    name = "getonbrd"
    scope = "programming"

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        jobs: list[RawJob] = []
        pages = ctx.max_pages or 2
        for page in range(1, pages + 1):
            data = ctx.http.get_json(GETONBOARD_API, params={
                "per_page": 100, "page": page, "expand": '["company","seniority"]'})
            jobs.extend(parse_getonbrd(data))
            if page >= int((data.get("meta") or {}).get("total_pages") or 1):
                break
        return jobs, False


def _join(parts: list[str]) -> str | None:
    return ", ".join(p for p in parts if p) or None


def parse_getonbrd(data: dict[str, Any]) -> list[RawJob]:
    out: list[RawJob] = []
    for item in data.get("data") or []:
        a = item.get("attributes") or {}
        url = (item.get("links") or {}).get("public_url")
        if not (item.get("id") and url and a.get("title")):
            continue
        company = (((a.get("company") or {}).get("data") or {}).get("attributes") or {})
        level = (((a.get("seniority") or {}).get("data") or {}).get("attributes") or {})
        # La descripción llega repartida en bloques con su encabezado.
        blocks = []
        for head, body in (("description_headline", "description"),
                           ("functions_headline", "functions"),
                           ("desirable_headline", "desirable"),
                           ("benefits_headline", "benefits")):  # fmt: skip
            if a.get(body):
                blocks.append(f"<h3>{a.get(head) or ''}</h3>{a[body]}")
        countries = [c for c in (a.get("countries") or []) if c and c != "Remote"]
        hint = {"fully_remote": "remote", "hybrid": "hybrid", "no_remote": "onsite"}.get(
            a.get("remote_modality") or "")
        out.append(RawJob(
            source="getonbrd",
            external_id=str(item["id"]),
            url=url,
            title=(a["title"] or "").strip(),
            company=(company.get("name") or "").strip(),
            scope="programming",
            location=_join(countries) or ("Remoto" if hint == "remote" else None),
            remote_hint=hint,
            description_html="".join(blocks) or None,
            posted_at=a.get("published_at"),
            extra={
                "seniority_hint": _gob_level(level.get("name")),
                "seniority_name": level.get("name"),
                "salary_min": a.get("min_salary"), "salary_max": a.get("max_salary"),
                "lang": a.get("lang"),
            },
        ))  # fmt: skip
    return out


# --------------------------------------------------------------------------- Jobicy

_JOBICY_LEVEL = {"entry-level, junior": "entry-level", "senior": "senior", "director": "director"}


class JobicySource(_MultiScopeBoard):
    name = "jobicy"
    # `geo=spain` incluye ofertas abiertas a España; `anywhere`, las de cualquier país.
    scopes = ("spain", "anywhere")

    def _fetch_scope(self, ctx: FetchContext, scope: str) -> list[RawJob]:
        data = ctx.http.get_json(JOBICY_API, params={"count": 100, "geo": scope, "industry": "dev"})
        return parse_jobicy(data, scope)


def parse_jobicy(data: dict[str, Any], scope: str = "spain") -> list[RawJob]:
    if data.get("success") is False:
        raise SourceError("Jobicy respondió success=false")
    out: list[RawJob] = []
    for j in data.get("jobs") or []:
        if not (j.get("id") and j.get("url") and j.get("jobTitle")):
            continue
        geo = re.sub(r"\s{2,}", " ", j.get("jobGeo") or "").strip()
        out.append(RawJob(
            source="jobicy",
            external_id=str(j["id"]),
            url=j["url"],
            title=j["jobTitle"].strip(),
            company=(j.get("companyName") or "").strip(),
            scope=scope,
            location=geo or None,
            remote_hint="remote",
            description_html=j.get("jobDescription") or j.get("jobExcerpt"),
            posted_at=j.get("pubDate"),
            extra={
                "seniority_hint": _JOBICY_LEVEL.get((j.get("jobLevel") or "").strip().lower()),
                "job_level": j.get("jobLevel"),
                "salary_min": j.get("salaryMin"), "salary_max": j.get("salaryMax"),
                "salary_currency": j.get("salaryCurrency"),
            },
        ))  # fmt: skip
    return out


# --------------------------------------------------------------------------- Working Nomads


class WorkingNomadsSource(_Board):
    name = "workingnomads"

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        return parse_workingnomads(ctx.http.get_json(WORKINGNOMADS_API)), False


def parse_workingnomads(data: list[dict[str, Any]]) -> list[RawJob]:
    out: list[RawJob] = []
    for j in data or []:
        if not isinstance(j, dict) or not j.get("url") or not j.get("title"):
            continue
        if (j.get("category_name") or "").lower() not in ("development", ""):
            continue
        # El id estable está en la URL de salida (/job/go/<id>/).
        m = re.search(r"/job/go/(\d+)", j["url"])
        out.append(RawJob(
            source="workingnomads",
            external_id=m.group(1) if m else j["url"],
            url=j["url"],
            title=j["title"].strip(),
            company=(j.get("company_name") or "").strip(),
            scope="all",
            location=(j.get("location") or "").strip() or None,
            remote_hint="remote",
            description_html=j.get("description"),
            posted_at=j.get("pub_date"),
            extra={"tags": [t for t in (j.get("tags") or "").split(",") if t]},
        ))  # fmt: skip
    return out


# --------------------------------------------------------------------------- We Work Remotely


class WeWorkRemotelySource(_Board):
    name = "weworkremotely"
    scope = "remote-programming-jobs"

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        return parse_wwr(ctx.http.get(WWR_RSS).content), False


def parse_wwr(xml: bytes) -> list[RawJob]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise SourceError("RSS de We Work Remotely inválido") from exc

    def t(item: ET.Element, tag: str) -> str:
        el = item.find(tag)
        return (el.text or "").strip() if el is not None and el.text else ""

    out: list[RawJob] = []
    for item in root.iter("item"):
        link, guid = t(item, "link"), t(item, "guid")
        raw_title = t(item, "title")
        if not (link and raw_title):
            continue
        company, sep, title = raw_title.partition(": ")  # «Empresa: Puesto»
        if not sep:
            company, title = "", raw_title
        region = t(item, "region")
        loc = _join([t(item, "country"), region]) or None
        out.append(RawJob(
            source="weworkremotely",
            external_id=guid or link,
            url=link,
            title=title.strip(),
            company=company.strip(),
            scope="remote-programming-jobs",
            location=loc,
            remote_hint="remote",
            description_html=t(item, "description") or None,
            posted_at=_rfc822(t(item, "pubDate")),
            extra={"category": t(item, "category"), "type": t(item, "type")},
        ))  # fmt: skip
    return out


def _rfc822(value: str) -> str | None:
    from email.utils import parsedate_to_datetime

    try:
        return parsedate_to_datetime(value).isoformat() if value else None
    except (TypeError, ValueError):
        return None
