"""Descubrir y guardar empresas con ATS público (`sources discover` / «Buscar empresa…»)."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString as DQ
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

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


# --------------------------------------------------------------------------- prune


@dataclass
class CompanyYield:
    """Lo que ha aportado una empresa de companies.yaml en la ventana de días."""

    company: Company
    seen: int  # ofertas vistas en la ventana (activas o no)
    relevant: int  # … relevantes para tu perfil (sin duplicados)
    junior: int  # … relevantes y junior / sin especificar / mid
    too_new: bool  # verificada hace menos de `days`: aún no se juzga

    @property
    def prune(self) -> bool:
        return not self.too_new and self.junior == 0


def company_yields(
    sf: sessionmaker[Session], companies: list[Company], *, days: int = 30,
    today: date | None = None,
) -> list[CompanyYield]:
    """Ofertas relevantes y de tu nivel que ha dado cada empresa en los últimos `days` días.

    Cuenta las vistas en la ventana (`last_seen_at`), estén activas o no, para no castigar a
    una empresa por una oferta junior que ya cerró.
    """
    from jobhunter.db.base import utcnow
    from jobhunter.db.models import Job, Seniority

    today = today or date.today()
    since = utcnow() - timedelta(days=days)
    level = (Seniority.JUNIOR, Seniority.UNKNOWN, Seniority.MID)
    out: list[CompanyYield] = []
    with sf() as s:
        for c in companies:
            base = select(func.count()).select_from(Job).where(
                Job.source == c.ats, Job.scope == c.slug, Job.last_seen_at >= since)
            rel = base.where(Job.is_relevant.is_(True), Job.duplicate_of_id.is_(None))
            verified = date.fromisoformat(c.verified) if c.verified else None
            out.append(CompanyYield(
                c, s.scalar(base) or 0, s.scalar(rel) or 0,
                s.scalar(rel.where(Job.seniority.in_(level))) or 0,
                verified is not None and (today - verified).days < days,
            ))  # fmt: skip
    return sorted(out, key=lambda y: (not y.prune, y.junior, y.relevant))


def retire_companies(
    companies: list[Company], *, path: Path | None = None, today: date | None = None
) -> int:
    """Comenta en companies.yaml las líneas de esas empresas (deja `.bak`). → nº retiradas.

    No borra nada: la línea queda como `# [retirada AAAA-MM-DD: sin ofertas de tu nivel] …`
    y se recupera quitando el comentario.
    """
    path = path or (get_paths().config_dir / "companies.yaml")
    stamp = (today or date.today()).isoformat()
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    done = 0
    for c in companies:
        slug = re.compile(rf"""slug:\s*["']?{re.escape(c.slug)}["']?\s*[,}}]""")
        ats = re.compile(rf"ats:\s*{re.escape(c.ats)}\b")
        for i, line in enumerate(lines):
            if not line.lstrip().startswith("#") and slug.search(line) and ats.search(line):
                indent = line[: len(line) - len(line.lstrip())]
                lines[i] = f"{indent}# [retirada {stamp}: sin ofertas de tu nivel] {line.lstrip()}"
                done += 1
                break
    if done:
        shutil.copyfile(path, path.with_suffix(".yaml.bak"))
        write_atomic(path, "".join(lines))
        load_companies(path)
    return done
