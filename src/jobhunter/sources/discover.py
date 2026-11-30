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
from jobhunter.sources.registry import ATS_SOURCES

SUFFIXES = ("hq", "inc", "careers", "jobs", "tech", "group", "global")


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


@dataclass
class ProbeReport:
    hits: list[ProbeHit] = field(default_factory=list)
    empty: list[tuple[str, str]] = field(default_factory=list)  # existe pero 0 ofertas
    errors: list[tuple[str, str, str]] = field(default_factory=list)
    tried: int = 0


def discover(
    http: HttpClient,
    company: str,
    *,
    ats: list[str] | None = None,
    slugs: list[str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> ProbeReport:
    report = ProbeReport()
    variants = slugs or slug_variants(company)
    for ats_name in ats or list(ATS_SOURCES):
        source = ATS_SOURCES[ats_name]([])
        for slug in variants:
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
            ))  # fmt: skip
    report.hits.sort(key=lambda h: (-h.spain_or_remote, -h.count))
    return report
