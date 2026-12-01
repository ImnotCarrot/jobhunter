"""Etiquetas del CV renderizado (ES/EN) y formato de fechas como en mi CV original."""

from __future__ import annotations

from jobhunter.cv.schema import PRESENT

LABELS: dict[str, dict[str, str]] = {
    "es": {
        "summary": "Perfil profesional",
        "skills": "Competencias técnicas",
        "experience": "Experiencia laboral",
        "projects": "Proyectos",
        "education": "Formación académica",
        "languages": "Idiomas",
        "certifications": "Certificaciones",
        "present": "Actualidad",
        "and": "y",
        "tech": "Tecnologías",
    },
    "en": {
        "summary": "Professional summary",
        "skills": "Technical skills",
        "experience": "Work experience",
        "projects": "Projects",
        "education": "Education",
        "languages": "Languages",
        "certifications": "Certifications",
        "present": "Present",
        "and": "and",
        "tech": "Tech",
    },
}

MONTHS = {
    "es": ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
           "Septiembre", "Octubre", "Noviembre", "Diciembre"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"],
}  # fmt: skip


def fmt_date(value: str, lang: str) -> str:
    if not value:
        return ""
    if value == PRESENT:
        return LABELS[lang]["present"]
    parts = value.split("-")
    if len(parts) >= 2:
        return f"{MONTHS[lang][int(parts[1]) - 1]} {parts[0]}"
    return parts[0]


def fmt_range(start: str, end: str, lang: str) -> str:
    s, e = fmt_date(start, lang), fmt_date(end, lang)
    if s and e and s != e:
        return f"{s} – {e}"
    return s or e


def fmt_periods(periods: list[tuple[str, str]], lang: str) -> str:
    parts = [fmt_range(s, e, lang) for s, e in periods]
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + f" {LABELS[lang]['and']} " + parts[-1]
