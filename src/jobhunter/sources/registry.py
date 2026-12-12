"""Registro de fuentes: nombre → constructor."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from jobhunter.sources.ashby import AshbySource
from jobhunter.sources.base import JobSource
from jobhunter.sources.boards import ArbeitnowSource, RemoteOKSource, RemotiveSource
from jobhunter.sources.boards_extra import (
    GetOnBoardSource,
    JobicySource,
    WeWorkRemotelySource,
    WorkingNomadsSource,
)
from jobhunter.sources.capgemini import CapgeminiSource
from jobhunter.sources.companies import Company
from jobhunter.sources.eures import EuresSource
from jobhunter.sources.greenhouse import GreenhouseSource
from jobhunter.sources.lever import LeverSource
from jobhunter.sources.personio import PersonioSource
from jobhunter.sources.recruitee import RecruiteeSource
from jobhunter.sources.smartrecruiters import SmartRecruitersSource
from jobhunter.sources.teamtailor import TeamtailorSource
from jobhunter.sources.workable import WorkableSource
from jobhunter.sources.workday import WorkdaySource

ATS_SOURCES: dict[str, type] = {
    "greenhouse": GreenhouseSource,
    "lever": LeverSource,
    "ashby": AshbySource,
    "recruitee": RecruiteeSource,
    "workable": WorkableSource,
    "personio": PersonioSource,
    "smartrecruiters": SmartRecruitersSource,
    "teamtailor": TeamtailorSource,
}
# ATS con empresas en companies.yaml pero sin slug adivinable (`sources discover` no los
# prueba): Workday necesita «tenant.wdN/site», que solo sale de la web de la empresa.
EXTRA_ATS_SOURCES: dict[str, type] = {"workday": WorkdaySource}


def _adzuna(_companies: list[Company]) -> JobSource:
    from jobhunter.sources.adzuna import AdzunaSource

    return AdzunaSource.from_env()


def _jooble(_companies: list[Company]) -> JobSource:
    from jobhunter.sources.jooble import JoobleSource

    return JoobleSource.from_env()


SOURCE_FACTORIES: dict[str, Callable[[list[Company]], JobSource]] = {
    **{name: (lambda companies, cls=cls: cls(companies))
       for name, cls in {**ATS_SOURCES, **EXTRA_ATS_SOURCES}.items()},
    "remotive": lambda _c: RemotiveSource(),
    "arbeitnow": lambda _c: ArbeitnowSource(),
    "remoteok": lambda _c: RemoteOKSource(),
    "getonbrd": lambda _c: GetOnBoardSource(),
    "jobicy": lambda _c: JobicySource(),
    "workingnomads": lambda _c: WorkingNomadsSource(),
    "weworkremotely": lambda _c: WeWorkRemotelySource(),
    "capgemini": lambda _c: CapgeminiSource(),
    "eures": lambda _c: EuresSource(),
    "adzuna": _adzuna,
    "jooble": _jooble,
}

# Variables de `.env` que exige cada fuente con clave.
REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    "adzuna": ("ADZUNA_APP_ID", "ADZUNA_APP_KEY"),
    "jooble": ("JOOBLE_API_KEY",),
}


def source_note(name: str, env: Mapping[str, str | None]) -> str:
    """Aviso para la pantalla de fuentes: qué falta para que funcione ('' = nada)."""
    missing = [k for k in REQUIRED_KEYS.get(name, ()) if not env.get(k)]
    return f"falta clave: {', '.join(missing)}" if missing else ""


# "manual" no se descarga: entra por `jobs add`.
NON_FETCH_SOURCES = frozenset({"manual"})
KNOWN_SOURCES = frozenset(SOURCE_FACTORIES) | NON_FETCH_SOURCES


def build_sources(names: list[str], companies: list[Company]) -> list[JobSource]:
    unknown = [n for n in names if n not in KNOWN_SOURCES]
    if unknown:
        raise ValueError(f"fuente(s) desconocida(s): {', '.join(unknown)}. "
                         f"Disponibles: {', '.join(sorted(KNOWN_SOURCES))}")  # fmt: skip
    return [SOURCE_FACTORIES[n](companies) for n in names if n not in NON_FETCH_SOURCES]
