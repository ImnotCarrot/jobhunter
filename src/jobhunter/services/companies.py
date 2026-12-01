"""Descubrir y guardar empresas con ATS público (`sources discover` / «Buscar empresa…»)."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path

from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString as DQ

from jobhunter.config import AppConfig, ConfigError, get_paths
from jobhunter.cv.yamlio import dumps, load_rt, write_atomic
from jobhunter.sources.companies import ATS_NAMES, Company, load_companies
from jobhunter.sources.discover import ProbeReport, discover
from jobhunter.sources.http import build_http_client


def discover_company(
    app_cfg: AppConfig,
    company: str,
    *,
    site: str | None = None,
    ats: list[str] | None = None,
    slugs: list[str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> ProbeReport:
    """Prueba variantes del nombre (y los enlaces de su web, si das `site`) contra cada ATS."""
    with build_http_client(app_cfg.collection) as http:
        return discover(http, company, ats=ats, slugs=slugs, site=site or None, progress=progress)


def add_company(
    name: str, ats: str, slug: str, *, path: Path | None = None, today: date | None = None
) -> Company:
    """Añade la empresa a config/companies.yaml conservando comentarios (deja `.bak`).

    Lanza `ConfigError` si el ATS no existe o la combinación ATS+slug ya está.
    """
    path = path or (get_paths().config_dir / "companies.yaml")
    if ats not in ATS_NAMES:
        raise ConfigError(f"ATS desconocido: {ats}. Opciones: {', '.join(ATS_NAMES)}")
    company = Company(name=name.strip(), ats=ats, slug=slug.strip(),  # type: ignore[arg-type]
                      verified=(today or date.today()).isoformat())  # fmt: skip
    if any(c.ats == ats and c.slug.lower() == company.slug.lower() for c in load_companies(path)):
        raise ConfigError(f"{ats}/{company.slug} ya está en {path.name}.")
    if path.is_file():
        data = load_rt(path)
        shutil.copyfile(path, path.with_suffix(".yaml.bak"))
    else:
        data = CommentedMap()
    if data.get("companies") is None:
        data["companies"] = CommentedSeq()
    entry = CommentedMap()
    entry["name"], entry["ats"] = DQ(company.name), company.ats
    entry["slug"], entry["verified"] = DQ(company.slug), DQ(company.verified)
    entry.fa.set_flow_style()
    data["companies"].append(entry)
    write_atomic(path, dumps(data))
    load_companies(path)  # relee con el esquema: si algo quedó mal, falla aquí
    return company
