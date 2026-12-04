"""Entidades a resaltar en una oferta: experiencia pedida, titulación y tecnologías."""

from __future__ import annotations

import re

from jobhunter.cv.aliases import TechAliases
from jobhunter.pipeline import experience, sections
from jobhunter.pipeline.match import technology_spans

EXPERIENCE, EDUCATION, TECH = "experience", "education", "tech"

_FIELD_ES = (
    r"(?:Ingenier[ií]a(?: (?:en |de |del )?(?:la )?(?:Inform[aá]tica|Software|Sistemas|"
    r"Computadores|Computaci[oó]n|Telecomunicaci(?:ones|[oó]n)|Datos))?|Inform[aá]tica|"
    r"Matem[aá]ticas|F[ií]sica|Computaci[oó]n|Telecomunicaciones|Inteligencia Artificial|"
    r"Ciencia de Datos|Desarrollo de Aplicaciones(?: (?:Web|Multiplataforma))?)"
)
_FIELD_EN = (
    r"(?:Computer Science|Computer Engineering|Software Engineering|Information Technology|"
    r"Mathematics|Physics|Engineering|Data Science)"
)
_CYCLE = r"(?:DAW|DAM|ASIR|SMR)"
_EDUCATION = re.compile(
    r"\b(?:"
    r"(?:Grado|Licenciatura|Titulaci[oó]n|Diplomatura|M[aá]ster)(?: universitari[oa])?"
    r" (?:en |de )" + _FIELD_ES + r"|"
    r"Ingenier[ií]a (?:en |de |del )?(?:la )?(?:Inform[aá]tica|Software|Computadores|"
    r"Telecomunicaci(?:ones|[oó]n))|Ingenier[oa](?:/a)? Inform[aá]tic[oa](?:/a)?|"
    r"(?:(?:Ciclo(?: Formativo)?|FP|Formaci[oó]n Profesional)(?: de)? )?Grado (?:Superior|Medio)"
    r"(?: (?:en |de )?(?:" + _CYCLE + r"(?:\s?/\s?" + _CYCLE + r")?|" + _FIELD_ES + r"))?|"
    r"Ciclo Formativo|Formaci[oó]n Profesional|"
    r"FP(?: (?:en )?" + _CYCLE + r"(?:\s?/\s?" + _CYCLE + r")?)?|"
    r"(?-i:" + _CYCLE + r")|Desarrollo de Aplicaciones (?:Web|Multiplataforma)|"
    r"(?:Bachelor|Master)(?:['’]s)? degree(?: in " + _FIELD_EN + r")?|"
    r"(?:Bachelor|Master)['’]s(?: in " + _FIELD_EN + r")?|"
    r"(?:university )?degree in " + _FIELD_EN + r"|"
    r"(?:Computer Science|Engineering|CS|STEM) degree|Computer Science|PhD|"
    r"(?:coding )?Boot ?camps?"
    r")(?!\w)",
    re.I,
)


def find_highlights(
    text: str, aliases: TechAliases, section: str = sections.ABOUT
) -> list[tuple[int, int, str]]:
    """(inicio, fin, tipo) sin solapes, en orden. La experiencia gana a la titulación y esta
    a las tecnologías."""
    found = [(m.start, m.end, EXPERIENCE) for m in experience.year_mentions(text, section)]
    found += [(a, b, EXPERIENCE) for a, b, _ in experience.no_experience_mentions(text)]
    found += [(a, b, EXPERIENCE) for a, b, _ in experience.junior_mentions(text)]
    found += [(m.start(), m.end(), EDUCATION) for m in _EDUCATION.finditer(text)]
    found += [(a, b, TECH) for a, b in technology_spans(aliases, text)]
    out: list[tuple[int, int, str]] = []
    for start, end, kind in found:  # por prioridad; a igual tipo, el primero encontrado
        if all(end <= a or start >= b for a, b, _ in out):
            out.append((start, end, kind))
    return sorted(out)
