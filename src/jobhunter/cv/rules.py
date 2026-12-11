"""Reglas que comparten el validador del CV y el de la carta.

Cada regla recibe el texto y contra qué compararlo, y devuelve una lista de `Issue`
(regla, motivo, gravedad). Quien la llama la convierte en `Violation` con su ruta.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from typing import Literal

from jobhunter.cv.facts import extract_numbers

Severity = Literal["error", "warning"]
Issue = tuple[str, str, Severity]  # (regla, motivo, gravedad)


def fold(s: str) -> str:
    """Minúsculas y sin tildes: «Gestión» → «gestion»."""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


def digits(n: str) -> str:
    return re.sub(r"\D", "", n)


# --------------------------------------------------------------------------- marcadores

PLACEHOLDER_RE = re.compile(
    r"\[[^\]]{0,60}\]|\{\{.*?\}\}|<[^<>]{1,40}>|\b(?:TODO|TBD|XXX|FIXME)\b|lorem ipsum|\.\.\.\]",
    re.I,
)


def placeholders(text: str, original: str = "") -> list[Issue]:
    """`[nombre]`, `{{...}}`, TODO… que no estaban ya en el original."""
    return [
        ("placeholder", f"marcador sin resolver «{m.group(0)}»", "error")
        for m in PLACEHOLDER_RE.finditer(text)
        if m.group(0) not in original
    ]


# --------------------------------------------------------------------------- cifras

NUMBER_WORDS = {
    "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "quince": 15, "veinte": 20,
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}  # fmt: skip
QUANTIFIERS = ("decenas", "docenas", "cientos", "centenares", "miles", "millones", "dozens",
               "hundreds", "thousands", "millions", "multiples", "numerous", "numerosos",
               "numerosas")  # fmt: skip


def _has_word(word: str, folded: str) -> bool:
    return re.search(rf"\b{word}\b", folded) is not None


def numbers(
    text: str, folded: str, allowed: Collection[str], reference: str, where: str
) -> list[Issue]:
    """Cifras («3», «20 %») y cantidades («tres», «cientos») sin respaldo.

    `allowed`: cifras permitidas (solo dígitos); `reference`: texto plegado con el que se
    compara una cantidad escrita con letras; `where`: «el original», «tu CV, la oferta ni tu
    nota»… para el mensaje.
    """
    out: list[Issue] = []
    for num in extract_numbers(text):
        d = digits(num)
        if d and d not in allowed:
            out.append(("number", f"la cifra «{num}» no está en {where}", "error"))
    for word, value in NUMBER_WORDS.items():
        if _has_word(word, folded) and not _has_word(word, reference) and str(value) not in allowed:
            out.append(("number", f"la cantidad «{word}» no está en {where}", "error"))
    for q in QUANTIFIERS:
        if _has_word(q, folded) and not _has_word(q, reference):
            out.append(("number", f"la cantidad «{q}» no está en {where}", "error"))
    return out


# --------------------------------------------------------------------------- años de experiencia

YEARS_RE = re.compile(
    r"(?:(\d+(?:[.,]\d+)?|un|una|one|a|an|" + "|".join(NUMBER_WORDS) + r")\s*\+?\s*"
    r"(?:anos?|years?)\s*(?:de|of)\s*(?:experiencia|experience|professional experience))"
    r"|(?:experiencia (?:profesional )?de (\d+|un|una|" + "|".join(NUMBER_WORDS) + r")\s*anos?)",
)


def years_value(raw: str) -> float | None:
    """«3» → 3, «tres» → 3, «un» → 1."""
    raw = raw.strip()
    if raw in ("un", "una", "one", "a", "an"):
        return 1
    if raw in NUMBER_WORDS:
        return NUMBER_WORDS[raw]
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return None


def years_claim(folded: str, tech_months: int) -> list[Issue]:
    """«3 años de experiencia» cuando las fechas del CV suman menos."""
    out: list[Issue] = []
    for m in YEARS_RE.finditer(folded):
        raw = m.group(1) or m.group(2) or ""
        claimed = years_value(raw)
        if claimed is not None and claimed * 12 > tech_months + 3:
            out.append((
                "years_claim",
                f"declara {raw} año(s) de experiencia; las fechas de tu experiencia técnica "
                f"suman {tech_months / 12:.1f}",
                "error",
            ))  # fmt: skip
    return out
