"""`jobhunter cv validate`: esquema (errores) + huecos y avisos del CV maestro.

Los mensajes señalan rutas e ids; no repiten datos personales (nombre, email, teléfono).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from jobhunter.cv.aliases import TechAliases
from jobhunter.cv.schema import (
    CVError,
    MasterCV,
    date_key,
    is_technical,
    parse_master_cv,
    read_yaml,
)
from jobhunter.cv.yamlio import count_review_marks

_PLACEHOLDER_RE = re.compile(r"\[\.\.\.\]|\{\{.*?\}\}|\bTODO\b|\bTBD\b|\bXXX\b|lorem ipsum", re.I)


@dataclass
class Issue:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


@dataclass
class ValidationReport:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    review_lines: list[int] = field(default_factory=list)
    cv: MasterCV | None = None

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_master(
    path: Path, aliases: TechAliases | None = None, today: date | None = None
) -> ValidationReport:
    report = ValidationReport()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        report.errors.append(Issue(str(path), "no existe (usa `jobhunter cv import`)"))
        return report
    report.review_lines = count_review_marks(raw)
    for line in report.review_lines:
        report.warnings.append(Issue(f"línea {line}", "marca # REVISAR pendiente"))
    try:
        cv = parse_master_cv(read_yaml(path), aliases)
    except CVError as exc:
        for line in str(exc).splitlines()[1:] or [str(exc)]:
            report.errors.append(Issue("esquema", line.strip().removeprefix("- ")))
        return report
    report.cv = cv
    report.warnings.extend(check_gaps(cv, today or date.today()))
    return report


def check_gaps(cv: MasterCV, today: date) -> list[Issue]:
    """Huecos y avisos del CV maestro (no impiden usarlo)."""
    return [
        *_gaps_basics(cv),
        *_gaps_experience(cv, today),
        *_gaps_education(cv, today),
        *_gaps_projects(cv),
        *_gaps_bullets(cv),
        *_gaps_texts(cv),
        *_gaps_skills(cv),
    ]


def _gaps_dates(path: str, start: str, end: str, today: date) -> list[Issue]:
    now = (today.year, today.month, today.day)
    out = []
    if not start:
        out.append(Issue(f"{path}.start", "sin fecha de inicio"))
    if not end:
        out.append(Issue(f"{path}.end", "sin fecha de fin (usa 'present' si sigue)"))
    s = date_key(start)
    if s and s > now:
        out.append(Issue(f"{path}.start", "fecha de inicio en el futuro"))
    e = date_key(end) if end and end != "present" else None
    if e and e > now:
        out.append(Issue(f"{path}.end",
                         "fecha de fin futura (¿prevista? indícalo o usa 'present')"))  # fmt: skip
    return out


def _gaps_basics(cv: MasterCV) -> list[Issue]:
    out = [Issue(f"basics.{k}", "vacío") for k in ("name", "email", "phone", "location")
           if not getattr(cv.basics, k)]  # fmt: skip
    if not cv.summary_variants:
        out.append(Issue("summary_variants", "sin resumen: añade al menos una variante"))
    return out


def _gaps_experience(cv: MasterCV, today: date) -> list[Issue]:
    if not cv.experience:
        return [Issue("experience", "vacío: incluye prácticas/FCT si las tienes")]
    out = []
    for i, x in enumerate(cv.experience):
        p = f"experience[{i}] ({x.id})"
        if not x.company or not x.role:
            out.append(Issue(p, "falta empresa o puesto"))
        out.extend(_gaps_dates(p, x.start, x.end, today))
        if not x.bullets:
            out.append(Issue(p, "sin bullets: describe qué hiciste y con qué"))
        elif len(x.bullets) < 2:
            out.append(Issue(p, "solo 1 bullet: añade más si hay material real"))
    return out


def _gaps_education(cv: MasterCV, today: date) -> list[Issue]:
    out = []
    for i, e in enumerate(cv.education):
        p = f"education[{i}] ({e.id})"
        if not e.institution or not e.degree:
            out.append(Issue(p, "falta centro o titulación"))
        out.extend(_gaps_dates(p, e.start, e.end, today))
    return out


def _gaps_projects(cv: MasterCV) -> list[Issue]:
    if not cv.projects:
        return [Issue("projects", "sin proyectos: en un perfil junior son lo más importante")]
    out = []
    for i, pr in enumerate(cv.projects):
        p = f"projects[{i}] ({pr.id})"
        if not pr.description:
            out.append(Issue(p, "sin descripción"))
        if not pr.bullets:
            out.append(Issue(p, "sin bullets"))
        if not pr.tech and not any(bl.tech for bl in pr.bullets):
            out.append(Issue(p, "sin tecnologías"))
    return out


def _gaps_bullets(cv: MasterCV) -> list[Issue]:
    non_tech = {x.id for x in cv.experience if not is_technical(x)}
    out = []
    for path, parent, bl in cv.iter_bullets():
        if not bl.tech and parent not in non_tech:
            out.append(Issue(f"{path} ({bl.id})", "bullet sin tecnologías"))
        if len(bl.text) < 25:
            out.append(Issue(f"{path} ({bl.id})", "bullet muy corto"))
    return out


def _gaps_texts(cv: MasterCV) -> list[Issue]:
    """Placeholders y textos repetidos."""
    out = []
    seen: dict[str, str] = {}
    for path, id_, text in cv.iter_texts():
        if _PLACEHOLDER_RE.search(text):
            out.append(Issue(f"{path} ({id_})", "contiene un placeholder (TODO, [...], {{…}})"))
        key = " ".join(text.lower().split())
        if key in seen:
            out.append(Issue(f"{path} ({id_})", f"texto duplicado de {seen[key]}"))
        else:
            seen[key] = id_
    return out


def _gaps_skills(cv: MasterCV) -> list[Issue]:
    """Tecnologías usadas que faltan en skills, y skills sin respaldo."""
    out = []
    used = cv.used_tech()
    skills = {s.lower() for s in cv.skill_names()}
    for tech in sorted(used, key=str.lower):
        if tech.lower() not in skills:
            out.append(Issue("skills", f"'{tech}' aparece en bullets/proyectos pero no en skills"))
    used_lower = {t.lower() for t in used}
    for name in cv.skills_needing_evidence():
        if name.lower() not in used_lower:
            out.append(Issue("skills", f"'{name}' no tiene respaldo en ningún bullet o proyecto"))
    if not cv.languages:
        out.append(Issue("languages", "vacío"))
    return out
