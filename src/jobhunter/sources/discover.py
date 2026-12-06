"""`sources discover "<empresa>"`: prueba variantes de slug contra cada ATS.

No escribe nada: muestra qué combinaciones devuelven ofertas para que yo confirme y
copie la línea a config/companies.yaml.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from jobhunter.pipeline.normalize import normalize
from jobhunter.sources.base import describe_error
from jobhunter.sources.http import HttpClient, HttpStatusError
from jobhunter.sources.registry import ATS_SOURCES, EXTRA_ATS_SOURCES

SUFFIXES = ("hq", "inc", "careers", "jobs", "tech", "group", "global", "es", "spain")

# Enlaces a ATS que aparecen en la web de empleo de una empresa → (ATS, slug).
_ATS_LINKS: dict[str, re.Pattern[str]] = {
    "greenhouse": re.compile(
        r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)", re.I),
    "lever": re.compile(r"jobs(?:\.eu)?\.lever\.co/([\w.-]+)", re.I),
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([\w.-]+)", re.I),
    "recruitee": re.compile(r"([\w-]+)\.recruitee\.com", re.I),
    "workable": re.compile(r"apply\.workable\.com/([\w-]+)", re.I),
    "personio": re.compile(r"([\w-]+)\.jobs\.personio\.(?:de|com)", re.I),
    "smartrecruiters": re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/([\w-]+)", re.I),
    "teamtailor": re.compile(r"([\w-]+)\.teamtailor\.com", re.I),
}
_NOT_SLUGS = frozenset({"www", "api", "embed", "careers", "jobs", "j", "app", "static", "cdn",
                        "career", "scripts", "images", "assets-aws", "tt"})
CAREER_PATHS = ("", "/careers", "/jobs", "/empleo", "/trabaja-con-nosotros")


def slug_variants(name: str, max_variants: int = 10) -> list[str]:
    base = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^A-Za-z0-9 ]+", " ", base).strip().lower()
    words = base.split()
    if not words:
        return []
    joined = "".join(words)
    out = [joined, "-".join(words), "_".join(words)]
    if len(words) > 1:
        out.append(words[0])
    out += [joined + s for s in SUFFIXES]
    seen: list[str] = []
    for v in out:
        if v and v not in seen:
            seen.append(v)
    return seen[:max_variants]


@dataclass
class ProbeHit:
    ats: str
    slug: str
    count: int
    api_company_name: str | None
    spain_or_remote: int
    sample_titles: list[str] = field(default_factory=list)
    complete: bool = True
    via: str = "variantes de nombre"  # o «enlace en la web de la empresa»


@dataclass
class ProbeReport:
    hits: list[ProbeHit] = field(default_factory=list)
    empty: list[tuple[str, str]] = field(default_factory=list)  # existe pero 0 ofertas
    errors: list[tuple[str, str, str]] = field(default_factory=list)
    tried: int = 0


def find_ats_links(html: str) -> list[tuple[str, str]]:
    """(ATS, slug) de los enlaces a tableros de empleo que contiene una página. Solo lee los
    textos de los `href`/`src`; no sigue ningún enlace."""
    found: list[tuple[str, str]] = []
    for ref in re.findall(r"""(?:href|src|data-src)\s*=\s*["']([^"']+)["']""", html, re.I):
        for ats_name, pat in _ATS_LINKS.items():
            m = pat.search(ref)
            if m and m.group(1).lower() not in _NOT_SLUGS and (ats_name, m.group(1)) not in found:
                found.append((ats_name, m.group(1)))
    return found


def links_from_site(
    http: HttpClient, site: str, progress: Callable[[str], None] | None = None
) -> tuple[list[tuple[str, str]], list[str]]:
    """Busca enlaces a ATS en la web de la empresa (respeta robots.txt). → (enlaces, avisos)."""
    base = site.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    found: list[tuple[str, str]] = []
    notes: list[str] = []
    for path in CAREER_PATHS:
        url = base + path
        if progress:
            progress(f"web: {url}")
        if not http.robots_allowed(url):
            notes.append(f"robots.txt no permite leer {url}")
            continue
        try:
            page = http.get(url, conditional=False).text
        except HttpStatusError as exc:
            if exc.status not in (400, 403, 404, 410):
                notes.append(f"{url}: {exc}")
            continue
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{url}: {describe_error(exc)}")
            continue
        found += [p for p in find_ats_links(page) if p not in found]
    return found, notes


def discover(
    http: HttpClient,
    company: str,
    *,
    ats: list[str] | None = None,
    slugs: list[str] | None = None,
    site: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> ProbeReport:
    report = ProbeReport()
    variants = slugs or slug_variants(company)
    allowed = ats or list(ATS_SOURCES)
    queue: list[tuple[str, str, str]] = []  # (ats, slug, vía)
    if site:
        links, notes = links_from_site(http, site, progress)
        report.errors += [("web", site, n) for n in notes]
        queue += [(a, sl, "enlace en la web de la empresa") for a, sl in links if a in allowed]
    for ats_name in allowed:
        for slug in variants:
            if not any(a == ats_name and sl.lower() == slug.lower() for a, sl, _ in queue):
                queue.append((ats_name, slug, "variantes de nombre"))
    for ats_name, slug, via in queue:
        # Workday solo se prueba si se pide expresamente (con su slug «tenant.wdN/site»).
        source = {**ATS_SOURCES, **EXTRA_ATS_SOURCES}[ats_name]([])
        report.tried += 1
        if progress:
            progress(f"{ats_name}: {slug}")
        try:
            res = source.probe(http, slug)
        except HttpStatusError as exc:
            if exc.status not in (400, 404, 410):
                report.errors.append((ats_name, slug, str(exc)))
            continue
        except Exception as exc:  # noqa: BLE001
            report.errors.append((ats_name, slug, describe_error(exc)))
            continue
        if not res.jobs:
            if res.api_company_name:
                report.empty.append((ats_name, slug))
            continue
        normalized = [normalize(j) for j in res.jobs]
        report.hits.append(ProbeHit(
            ats=ats_name,
            slug=slug,
            count=len(res.jobs),
            api_company_name=res.api_company_name,
            spain_or_remote=sum(1 for n in normalized
                                if n.in_spain or n.remote_type.value == "remote"),
            sample_titles=[n.title for n in normalized[:3]],
            complete=res.complete,
            via=via,
        ))  # fmt: skip
    report.hits.sort(key=lambda h: (-h.spain_or_remote, -h.count))
    return report
