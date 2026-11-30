"""Tableros/agregadores con API pública sin clave: Remotive, Arbeitnow, RemoteOK.

Verificados 2026-11-30. Términos (resumen, ver docs/JOB_SOURCES.md):
- Remotive: máx. ~4 peticiones/día, retraso de 24 h, citar y enlazar a Remotive.
- Arbeitnow: API gratuita, "no abusar"; 300 ofertas por página.
- RemoteOK: enlazar a la URL de Remote OK y citarla como fuente.
Uso personal: guardamos siempre la URL original de la oferta y la fuente.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, describe_error

REMOTIVE_API = "https://remotive.com/api/remote-jobs"
ARBEITNOW_API = "https://www.arbeitnow.com/api/job-board-api"
REMOTEOK_API = "https://remoteok.com/api"


class _Board:
    name = ""
    complete_listing = False
    scope = "all"

    def fetch(self, ctx: FetchContext) -> Iterator[ScopeResult]:
        try:
            jobs, complete = self._fetch(ctx)
        except Exception as exc:  # noqa: BLE001
            yield ScopeResult(scope=self.scope, error=describe_error(exc))
            return
        yield ScopeResult(scope=self.scope, jobs=jobs, complete=complete)

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        raise NotImplementedError


class RemotiveSource(_Board):
    name = "remotive"
    complete_listing = True  # devuelve la categoría completa
    scope = "software-dev"

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        data = ctx.http.get_json(REMOTIVE_API, params={"category": self.scope})
        return parse_remotive(data, self.scope), True


def parse_remotive(data: dict, scope: str = "software-dev") -> list[RawJob]:
    return [
        RawJob(
            source="remotive",
            external_id=str(j["id"]),
            url=j.get("url") or "",
            title=(j.get("title") or "").strip(),
            company=(j.get("company_name") or "").strip(),
            scope=scope,
            location=j.get("candidate_required_location") or None,
            remote_hint="remote",
            description_html=j.get("description"),
            posted_at=j.get("publication_date"),
            extra={"tags": j.get("tags") or [], "job_type": j.get("job_type"),
                   "salary": j.get("salary") or None},
        )  # fmt: skip
        for j in data.get("jobs") or []
    ]


class ArbeitnowSource(_Board):
    name = "arbeitnow"

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        jobs: list[RawJob] = []
        pages = ctx.max_pages or 2
        for page in range(1, pages + 1):
            data = ctx.http.get_json(ARBEITNOW_API, params={"page": page})
            jobs.extend(parse_arbeitnow(data))
            if not (data.get("links") or {}).get("next"):
                break
        return jobs, False


# Arbeitnow añade al final un enlace promocional que cambia en cada respuesta
# ("Find more <a …>English Speaking Jobs in Germany</a>"): sin quitarlo, cada ejecución
# vería la oferta como modificada.
_ARBEITNOW_PROMO = re.compile(
    r"Find(?:\s+more)?\s*<a\s+href=\"https?://(?:www\.)?arbeitnow\.[a-z.]+[^\"]*\"[^>]*>[^<]*</a>"
    r"[^<]*",
    re.I,
)


def _strip_arbeitnow_promo(html: str | None) -> str | None:
    if not html:
        return html
    out = _ARBEITNOW_PROMO.sub("", html)
    return re.sub(r"<p>\s*</p>", "", out).rstrip()


def parse_arbeitnow(data: dict) -> list[RawJob]:
    return [
        RawJob(
            source="arbeitnow",
            external_id=j["slug"],
            url=j.get("url") or "",
            title=(j.get("title") or "").strip(),
            company=(j.get("company_name") or "").strip(),
            scope="all",
            location=j.get("location") or None,
            remote_hint=True if j.get("remote") else None,
            description_html=_strip_arbeitnow_promo(j.get("description")),
            posted_at=j.get("created_at"),
            extra={"tags": j.get("tags") or [], "job_types": j.get("job_types") or []},
        )
        for j in data.get("data") or []
        if j.get("slug")
    ]


class RemoteOKSource(_Board):
    name = "remoteok"

    def _fetch(self, ctx: FetchContext) -> tuple[list[RawJob], bool]:
        return parse_remoteok(ctx.http.get_json(REMOTEOK_API)), False


def parse_remoteok(data: list) -> list[RawJob]:
    out = []
    for j in data or []:
        # El primer elemento es el aviso legal, sin id.
        if not isinstance(j, dict) or not j.get("id") or not j.get("position"):
            continue
        out.append(RawJob(
            source="remoteok",
            external_id=str(j["id"]),
            url=j.get("url") or "",
            title=j["position"].strip(),
            company=(j.get("company") or "").strip(),
            scope="all",
            location=j.get("location") or None,
            remote_hint="remote",
            description_html=j.get("description"),
            posted_at=j.get("date") or j.get("epoch"),
            extra={"tags": j.get("tags") or [],
                   "salary_min": j.get("salary_min") or None,
                   "salary_max": j.get("salary_max") or None},
        ))  # fmt: skip
    return out
