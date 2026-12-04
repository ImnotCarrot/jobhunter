"""Etiqueta de experiencia de una oferta, por reglas (ES/EN) y con motivo. Sin LLM.

- Pide 2 años o más (también rangos cuyo límite superior llega a 2) → `senior`: descartada.
- Pide 1 año (o 12 meses) → `mid`.
- Dice expresamente que no hace falta experiencia → `junior`.
- Sin años exigidos, pero dice «junior», «entry level» o «recién titulado» → `junior`.
- No dice nada → `unknown` («Sin especificar»); no se descarta.

La descripción manda sobre el título. El título solo decide si la descripción no dice nada
sobre experiencia: sus años, su «sin experiencia» o su «junior», y un «senior»/«lead» descarta.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from jobhunter.db.models import Seniority
from jobhunter.pipeline import experience, sections

# --------------------------------------------------------------------------- título

_STRONG_SENIOR = (
    r"senior", r"sr\.?", r"lead", r"tech lead", r"team lead", r"staff", r"principal",
    r"head of", r"director", r"arquitect[oa]", r"architect", r"chief", r"vp", r"cto",
    r"expert[oe]?", r"leiter(?:in)?", r"teamlead",
)  # fmt: skip
_WEAK_SENIOR = (r"manager", r"jef[ea] de", r"responsable de")
def _word_re(words: Iterable[str]) -> re.Pattern[str]:
    return re.compile(r"(?<![\w])(" + "|".join(words) + r")(?![\w])", re.I)


# Cómo se le enseña cada valor al usuario.
LABELS = {Seniority.JUNIOR: "Junior", Seniority.MID: "Mid", Seniority.UNKNOWN: "Sin especificar",
          Seniority.SENIOR: "Descartada (exp.)"}  # fmt: skip

# Palabras que en un título bastan solas (en una descripción serían ambiguas).
_TITLE_ENTRY = _word_re(
    ("graduate", "grad", "intern", "internship", "trainee", r"becari[oa]s?", "beca",
     r"pr[aá]cticas")
)
_SENIORITY_WORD = re.compile("|".join((*_STRONG_SENIOR, r"s[eé]nior")), re.I)


def is_seniority_word(word: str) -> bool:
    """¿Es una palabra de nivel (senior, lead…) y no de puesto (manager)?"""
    return bool(_SENIORITY_WORD.fullmatch(word.strip()))


@dataclass
class SeniorityResult:
    seniority: Seniority
    reason: str


def _from_requirement(
    req: experience.Requirement, where: str, max_years: int
) -> SeniorityResult | None:
    years = req.years
    if years and years.high >= max_years + 1:
        return SeniorityResult(Seniority.SENIOR, f"descartada, {where} pide {years.high:g} años: "
                               f"«{years.snippet}»")  # fmt: skip
    if req.none_needed:
        return SeniorityResult(Seniority.JUNIOR, f"{where}: «{req.none_needed}»")
    if years is None:
        return None
    if years.high >= 1:
        return SeniorityResult(Seniority.MID, f"{where} pide experiencia: «{years.snippet}»")
    if years.high == 0:
        return SeniorityResult(Seniority.JUNIOR, f"{where}: «{years.snippet}»")
    return SeniorityResult(Seniority.UNKNOWN, f"{where} pide menos de un año: «{years.snippet}»")


def classify(
    title: str,
    text: str,
    *,
    max_years_required: int = 1,
    extra_exclude_title: Iterable[str] = (),
) -> SeniorityResult:
    body = experience.scan(text)
    head = experience.scan(title, section=sections.REQUIREMENTS)
    entry = _TITLE_ENTRY.search(title)
    in_title = head.junior or (entry.group(0) if entry else None)
    sources = ((body, body.junior, "la descripción"), (head, in_title, "el título"))
    for req, junior, where in sources:
        found = _from_requirement(req, where, max_years_required)
        # Los años exigidos mandan; «junior» decide si no los hay (o no llegan a uno).
        if junior and (found is None or found.seniority is Seniority.UNKNOWN):
            return SeniorityResult(Seniority.JUNIOR, f"{where} dice «{junior}»")
        if found:
            return found
    strong = list(_STRONG_SENIOR) + [re.escape(w) for w in extra_exclude_title
                                     if w.lower() not in ("manager",)]  # fmt: skip
    senior_m = _word_re(strong).search(title) or _word_re(_WEAK_SENIOR).search(title)
    if senior_m:
        return SeniorityResult(Seniority.SENIOR, f"descartada, el título contiene "
                               f"«{senior_m.group(0)}» y la descripción no indica años")
    return SeniorityResult(Seniority.UNKNOWN, "no menciona requisitos de experiencia")
