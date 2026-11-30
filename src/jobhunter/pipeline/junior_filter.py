"""Clasificación de seniority por reglas (ES/EN), con motivo. Sin LLM en esta fase.

Orden: señales del título → años pedidos en el texto → frases de entrada en el texto →
pista del ATS (p. ej. Personio `seniority`) → unknown. Las `unknown` no se descartan.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from jobhunter.db.models import Seniority

# --------------------------------------------------------------------------- título

_STRONG_SENIOR = (
    r"senior", r"sr\.?", r"lead", r"tech lead", r"team lead", r"staff", r"principal",
    r"head of", r"director", r"arquitect[oa]", r"architect", r"chief", r"vp", r"cto",
    r"expert[oe]?", r"leiter(?:in)?", r"teamlead",
)  # fmt: skip
_WEAK_SENIOR = (r"manager", r"jef[ea] de", r"responsable de")
_MID = (r"mid", r"mid[- ]level", r"semi[- ]?senior", r"ssr", r"intermediate", r"ii", r"iii")
_JUNIOR = (
    r"junior", r"jr\.?", r"trainee", r"graduate", r"grad", r"new grad", r"entry[- ]level",
    r"intern", r"internship", r"becari[oa]s?", r"pr[aá]cticas", r"apprentice", r"aprendiz",
    r"werkstudent(?:in)?", r"praktikum", r"praktikant(?:in)?", r"early[- ]career",
    r"auszubildende[r]?", r"fp dual", r"fct",
)  # fmt: skip


def _word_re(words: Iterable[str]) -> re.Pattern[str]:
    return re.compile(r"(?<![\w])(" + "|".join(words) + r")(?![\w])", re.I)


_TITLE_JUNIOR = _word_re(_JUNIOR)
_TITLE_MID = re.compile(r"(?<![\w])(mid[- ]level|mid|semi[- ]?senior|ssr|intermediate)(?![\w])"
                        r"|\b(?:engineer|developer|programmer|ingenier[oa]|desarrollador[a]?)"
                        r"\s+(ii|iii|2|3)\b", re.I)  # fmt: skip

# --------------------------------------------------------------------------- años

_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "cero": 0, "un": 1, "uno": 1, "una": 1, "dos": 2,
    "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9,
    "diez": 10, "ein": 1, "einem": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5,
}  # fmt: skip
_NUM = r"(\d{1,2}|" + "|".join(_NUM_WORDS) + r")"
_YEARS = re.compile(
    r"(?<![\w.])" + _NUM + r"\s*(?:\+|or more|o más|o mas)?\s*"
    r"(?:(?:-|–|to|a|y|bis)\s*" + _NUM + r"\s*\+?\s*)?"
    r"(?:years?|yrs?|años|año|anos|ano|jahre[n]?)\b",
    re.I,
)
_EXPERIENCE = re.compile(r"experienc|experiencia|berufserfahrung|erfahrung|\bexp\b", re.I)
_SOFT = re.compile(
    r"valorable|deseable|se valorar|nice to have|is a plus|a plus|preferred|ideally|"
    r"bonus|wünschenswert|no es imprescindible|not required", re.I
)
# Lo que dice la empresa de sí misma ("más de 20 años de experiencia en el sector").
_MAX_PLAUSIBLE_YEARS = 15

_TEXT_JUNIOR = re.compile(
    r"reci[eé]n titulad[oa]s?|reci[eé]n graduad[oa]s?|sin experiencia(?: previa)?|"
    r"no (?:se requiere|requiere|es necesaria) experiencia|primer empleo|"
    r"primera experiencia laboral|"
    r"no (?:prior |previous |professional )?experience (?:is )?(?:required|needed|necessary)|"
    r"entry[- ]level|new grad(?:uate)?s?|recent graduates?|first job|"
    r"perfil junior|posici[oó]n junior|junior (?:role|position)|"
    r"berufseinsteiger(?:in)?|absolvent(?:in|en)?",
    re.I,
)

# Pistas de seniority que dan algunos ATS.
_HINTS = {
    "entry-level": Seniority.JUNIOR, "entry_level": Seniority.JUNIOR,
    "internship": Seniority.JUNIOR, "student": Seniority.JUNIOR, "graduate": Seniority.JUNIOR,
    "associate": Seniority.JUNIOR,
    "experienced": Seniority.MID, "mid_senior_level": Seniority.MID,
    "mid-senior level": Seniority.MID,
    "senior": Seniority.SENIOR, "director": Seniority.SENIOR, "executive": Seniority.SENIOR,
    "lead": Seniority.SENIOR,
}  # fmt: skip


def _to_int(tok: str | None) -> int | None:
    if tok is None:
        return None
    tok = tok.lower()
    return int(tok) if tok.isdigit() else _NUM_WORDS.get(tok)


@dataclass
class YearsMatch:
    years: int
    snippet: str


def required_years(text: str) -> YearsMatch | None:
    """Mayor nº mínimo de años de experiencia exigidos (ignora 'valorable', etc.)."""
    best: YearsMatch | None = None
    for m in _YEARS.finditer(text):
        lo = _to_int(m.group(1))
        if lo is None:
            continue
        before = text[max(0, m.start() - 60): m.start()]
        after = text[m.end(): m.end() + 70]
        if not _EXPERIENCE.search(before + " " + after):
            continue
        # Cortar la ventana en el final de la frase para el filtro de "valorable".
        sentence = re.split(r"[.\n;]", after, maxsplit=1)[0]
        if _SOFT.search(before[-30:] + sentence):
            continue
        if lo > _MAX_PLAUSIBLE_YEARS:
            continue
        snippet = re.sub(r"\s+", " ", text[max(0, m.start() - 25): m.end() + 30]).strip()
        if best is None or lo > best.years:
            best = YearsMatch(lo, snippet)
    return best


@dataclass
class SeniorityResult:
    seniority: Seniority
    reason: str


def classify(
    title: str,
    text: str,
    *,
    max_years_required: int = 1,
    extra_exclude_title: Iterable[str] = (),
    hint: str | None = None,
) -> SeniorityResult:
    strong = list(_STRONG_SENIOR) + [re.escape(w) for w in extra_exclude_title
                                     if w.lower() not in ("manager",)]  # fmt: skip
    strong_m = _word_re(strong).search(title)
    weak_m = _word_re(_WEAK_SENIOR).search(title)
    junior_m = _TITLE_JUNIOR.search(title)
    mid_m = _TITLE_MID.search(title)
    years = required_years(text)

    def years_level(y: int) -> Seniority:
        if y <= max_years_required:
            return Seniority.JUNIOR
        return Seniority.MID if y <= 4 else Seniority.SENIOR

    # 1. Título
    if strong_m and not junior_m:
        return SeniorityResult(Seniority.SENIOR, f"título contiene «{strong_m.group(0)}»")
    if junior_m and strong_m:
        if years:
            lvl = years_level(years.years)
            return SeniorityResult(lvl, f"título mixto («{junior_m.group(0)}»/«"
                                   f"{strong_m.group(0)}»); texto: «{years.snippet}»")  # fmt: skip
        return SeniorityResult(Seniority.UNKNOWN, f"título mixto («{junior_m.group(0)}» y "
                               f"«{strong_m.group(0)}»)")  # fmt: skip
    if junior_m:
        if years and years.years >= 3:
            return SeniorityResult(Seniority.MID, f"título «{junior_m.group(0)}» pero pide "
                                   f"{years.years} años: «{years.snippet}»")  # fmt: skip
        note = ""
        if years and years.years > max_years_required:
            note = f" (ojo: pide {years.years} años)"
        return SeniorityResult(Seniority.JUNIOR, f"título contiene «{junior_m.group(0)}»{note}")
    if mid_m:
        return SeniorityResult(Seniority.MID, f"título contiene «{mid_m.group(0)}»")
    if weak_m and not years:
        return SeniorityResult(Seniority.SENIOR, f"título contiene «{weak_m.group(0)}»")

    # 2. Años exigidos en el texto
    if years:
        lvl = years_level(years.years)
        return SeniorityResult(lvl, f"pide {years.years} año(s) (máx. {max_years_required}): "
                               f"«{years.snippet}»")  # fmt: skip

    # 3. Frases de entrada
    pos = _TEXT_JUNIOR.search(text)
    if pos:
        return SeniorityResult(Seniority.JUNIOR, f"texto: «{pos.group(0)}»")

    # 4. Pista del ATS
    if hint:
        lvl = _HINTS.get(str(hint).strip().lower())
        if lvl is not None:
            return SeniorityResult(lvl, f"nivel indicado por el ATS: «{hint}»")

    return SeniorityResult(Seniority.UNKNOWN, "sin señales de seniority")
