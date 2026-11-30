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
    w: list[Issue] = []
    add = lambda p, m: w.append(Issue(p, m))  # noqa: E731

    b = cv.basics
    for key in ("name", "email", "phone", "location"):
        if not getattr(b, key):
            add(f"basics.{key}", "vacío")
    if not cv.summary_variants:
        add("summary_variants", "sin resumen: añade al menos una variante")

    now_key = (today.year, today.month, today.day)

    def dates(path: str, start: str, end: str, *, needs_end: bool = True) -> None:
        if not start:
            add(f"{path}.start", "sin fecha de inicio")
        if needs_end and not end:
            add(f"{path}.end", "sin fecha de fin (usa 'present' si sigue)")
        s = date_key(start)
        if s and s > now_key:
            add(f"{path}.start", "fecha de inicio en el futuro")
        e = date_key(end) if end and end != "present" else None
        if e and e > now_key:
            add(f"{path}.end", "fecha de fin futura (¿prevista? indícalo o usa 'present')")

    if not cv.experience:
        add("experience", "vacío: incluye prácticas/FCT si las tienes")
    for i, x in enumerate(cv.experience):
        p = f"experience[{i}] ({x.id})"
        if not x.company or not x.role:
            add(p, "falta empresa o puesto")
        dates(p, x.start, x.end)
        if not x.bullets:
            add(p, "sin bullets: describe qué hiciste y con qué")
        elif len(x.bullets) < 2:
            add(p, "solo 1 bullet: añade más si hay material real")

    for i, e in enumerate(cv.education):
        p = f"education[{i}] ({e.id})"
        if not e.institution or not e.degree:
            add(p, "falta centro o titulación")
        dates(p, e.start, e.end)

    if not cv.projects:
        add("projects", "sin proyectos: en un perfil junior son lo más importante")
    for i, pr in enumerate(cv.projects):
        p = f"projects[{i}] ({pr.id})"
        if not pr.description:
            add(p, "sin descripción")
        if not pr.bullets:
            add(p, "sin bullets")
        if not pr.tech and not any(bl.tech for bl in pr.bullets):
            add(p, "sin tecnologías")

    non_tech = {x.id for x in cv.experience if not is_technical(x)}
    for path, parent, bl in cv.iter_bullets():
        if not bl.tech and parent not in non_tech:
            add(f"{path} ({bl.id})", "bullet sin tecnologías")
        if len(bl.text) < 25:
            add(f"{path} ({bl.id})", "bullet muy corto")

    seen_texts: dict[str, str] = {}
    for path, id_, text in cv.iter_texts():
        if _PLACEHOLDER_RE.search(text):
            add(f"{path} ({id_})", "contiene un placeholder (TODO, [...], {{…}})")
        key = " ".join(text.lower().split())
        if key in seen_texts:
            add(f"{path} ({id_})", f"texto duplicado de {seen_texts[key]}")
        else:
            seen_texts[key] = id_

    used = cv.used_tech()
    skills = {s.lower() for s in cv.skill_names()}
    for tech in sorted(used, key=str.lower):
        if tech.lower() not in skills:
            add("skills", f"'{tech}' aparece en bullets/proyectos pero no en skills")
    used_lower = {t.lower() for t in used}
    for name in cv.skills_needing_evidence():
        if name.lower() not in used_lower:
            add("skills", f"'{name}' no tiene respaldo en ningún bullet o proyecto")
    if not cv.languages:
        add("languages", "vacío")
    return w
