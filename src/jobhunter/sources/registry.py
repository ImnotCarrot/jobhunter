"""Registro de fuentes: nombre → constructor."""

from __future__ import annotations

from collections.abc import Callable

from jobhunter.sources.ashby import AshbySource
from jobhunter.sources.base import JobSource
from jobhunter.sources.boards import ArbeitnowSource, RemoteOKSource, RemotiveSource
from jobhunter.sources.companies import Company
from jobhunter.sources.greenhouse import GreenhouseSource
from jobhunter.sources.lever import LeverSource
from jobhunter.sources.personio import PersonioSource
from jobhunter.sources.recruitee import RecruiteeSource
from jobhunter.sources.smartrecruiters import SmartRecruitersSource
from jobhunter.sources.workable import WorkableSource

ATS_SOURCES: dict[str, type] = {
    "greenhouse": GreenhouseSource,
    "lever": LeverSource,
    "ashby": AshbySource,
    "recruitee": RecruiteeSource,
    "workable": WorkableSource,
    "personio": PersonioSource,
    "smartrecruiters": SmartRecruitersSource,
}


def _adzuna(_companies: list[Company]) -> JobSource:
    from jobhunter.sources.adzuna import AdzunaSource

    return AdzunaSource.from_env()


SOURCE_FACTORIES: dict[str, Callable[[list[Company]], JobSource]] = {
    **{name: (lambda companies, cls=cls: cls(companies)) for name, cls in ATS_SOURCES.items()},
    "remotive": lambda _c: RemotiveSource(),
    "arbeitnow": lambda _c: ArbeitnowSource(),
    "remoteok": lambda _c: RemoteOKSource(),
    "adzuna": _adzuna,
}

# "manual" no se descarga: entra por `jobs add`.
NON_FETCH_SOURCES = frozenset({"manual"})
KNOWN_SOURCES = frozenset(SOURCE_FACTORIES) | NON_FETCH_SOURCES


def build_sources(names: list[str], companies: list[Company]) -> list[JobSource]:
    unknown = [n for n in names if n not in KNOWN_SOURCES]
    if unknown:
        raise ValueError(f"fuente(s) desconocida(s): {', '.join(unknown)}. "
                         f"Disponibles: {', '.join(sorted(KNOWN_SOURCES))}")  # fmt: skip
    return [SOURCE_FACTORIES[n](companies) for n in names if n not in NON_FETCH_SOURCES]
