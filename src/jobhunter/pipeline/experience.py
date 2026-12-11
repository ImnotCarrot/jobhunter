"""Menciones de experiencia en el texto de una oferta (ES/EN): años, meses y «sin experiencia».

Solo extrae; qué etiqueta le toca a la oferta lo decide `junior_filter`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from jobhunter.pipeline import sections

# ----------------------------------------------------------------- cantidades («3+ años»)

_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "cero": 0, "un": 1, "uno": 1, "una": 1,
    "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9,
    "diez": 10, "doce": 12,
}  # fmt: skip
# Una cifra («3», «1,5») o un número escrito («three», «dos»).
_NUMBER = r"(?:\d{1,2}(?:[.,]\d)?|(?:" + "|".join(_NUM_WORDS) + r")(?![a-zñ]))"
_PAREN = r"(?:\s*\(\w{1,6}\))?"  # «three (3) years»
_OR_MORE = r"(?:\+|or more|or above|o más|o mas)?"
_RANGE_SEP = r"(?:-|–|—|/|to\b|a\b|y\b|o\b|or\b|and\b|hasta\b)"  # «3 a 5», «2-4»
_UNIT = r"(?P<unit>years?|yrs?|años?|anos?|months?|meses|mes)(?![a-zñ])"
_AMOUNT = re.compile(
    r"(?<![\w.,])"  # no va pegada a otra cifra ni a una palabra
    r"(?P<plus>\+\s?)?"  # «+2 años»
    rf"(?P<lo>{_NUMBER}){_PAREN}\s*{_OR_MORE}\s*"  # primera cifra
    rf"(?:{_RANGE_SEP}\s*(?P<hi>{_NUMBER}){_PAREN}\s*\+?)?"  # segunda cifra, si es un rango
    rf"[\s\-]*{_UNIT}",
    re.I,
)

# ----------------------------------------------------------------- contexto de la frase

_EXPERIENCE = re.compile(
    r"experienc|experiencia|\bexp\b|trabajando|desarrollando|programando|"
    r"\bworking\b|\bdeveloping\b", re.I
)
_MINIMUM = re.compile(r"(?:m[ií]nimo|minimum|min\.|at least|al menos)\W*(?:de |of )?$", re.I)
# La frase habla de quien se postula: «el candidato tendrá más de 6 años en Java».
_CANDIDATE = re.compile(
    r"\b(?:candidat\w+|tendr[aá]s?|requiere\w*|buscamos|perfil|you have|you bring)\b", re.I
)
_SOFT = re.compile(
    r"valorable|deseable|se valorar|valoraremos|nice to have|\ba plus\b|preferred|"
    r"preferably|preferiblemente|ideally|idealmente|bonus|"
    r"no (?:es )?imprescindible|not (?:required|necessary|mandatory)", re.I
)
# «preferiblemente en banca»: seguido de algo, matiza ese algo y no los años.
_HEDGE_DETAIL = re.compile(
    r"\b(?:preferably|preferiblemente|preferentemente|ideally|idealmente)\b(?=\s+\w)", re.I
)
_CLAUSE = re.compile(r"[,()]|\s[-–—]\s")
# Palabras que pueden acompañar a un marcador sin que pase a hablar de otra cosa.
_FILLER = re.compile(
    r"\b(?:aunque|pero|but|though|is|it'?s|es|ser[ií]a|se|muy|highly|strongly|very|not|no|"
    r"required|mandatory|necessary|imprescindible|obligatori[oa]|positivamente|you)\b", re.I
)
_SOFT_LABEL = re.compile(r"^\W*(?:" + _SOFT.pattern + r")[^:]{0,30}:", re.I)
# Cifras que no son experiencia: contratos, estudios, edades, plazos…
_NOT_BEFORE = re.compile(
    r"(?:contrato|contract|duraci[oó]n|duration|grado|carrera|ciclo|formativo|superior|"
    r"programa|program|periodo|período|vesting|cada|every|after|despu[eé]s|tras|"
    r"within|last|next|past|first|[uú]ltimos|pr[oó]ximos|primeros|hace|pr[aá]cticas|"
    r"internship|beca)\s*(?:de|of|is|:|\()?\s*$", re.I
)
_NOT_AFTER = re.compile(
    r"^[\s\-]*(?:old\b|de edad|(?:university |college )?(?:degree|programme|program\b|contract|"
    r"internship|vesting|cliff|ago\b)|de (?:contrato|duraci[oó]n|historia|trayectoria|vida)|"
    r"en el mercado|in business|of history)", re.I
)
_COMPANY = re.compile(
    r"\b(?:somos|llevamos|contamos con|nuestr[ao]s? (?:empresa|compañ[ií]a|trayectoria)|"
    r"(?:empresa|compañ[ií]a|consultora|company) (?:con|with)|we(?: have|'ve|’ve) been|"
    r"founded|fundada|desde hace)\b", re.I
)
_MAX_PLAUSIBLE_YEARS = 15  # más es lo que la empresa cuenta de sí misma
_SENTENCE_END = re.compile(r"[.;!?](?=\s)|•")

# ----------------------------------------------------------------- «sin experiencia»

_KIND_ES = r"(?: (?:previa|laboral|profesional))*"  # «experiencia previa laboral»
_NOT_WITH_ES = r"(?! (?:en|con)\b)"  # «sin experiencia en Java» habla de Java, no del puesto
_NOT_WITH_EN = r"(?! (?:with|in)\b)"
_KIND_EN = r"(?:(?:prior|previous|professional|work|working) )*"
_NO_EXPERIENCE_PATTERNS = [
    rf"sin (?:necesidad de )?experiencia{_KIND_ES}{_NOT_WITH_ES}",
    r"no (?:se )?(?:requiere|requerimos|necesita|necesitas|necesitamos|precisa|exige|pedimos)n?"
    rf" (?:de )?(?:tener )?experiencia{_KIND_ES}{_NOT_WITH_ES}",
    r"no (?:es|hace falta|ser[aá]) (?:necesari[ao] |imprescindible |obligatori[ao] )?"
    rf"(?:tener |contar con )?experiencia{_KIND_ES}{_NOT_WITH_ES}",
    r"experiencia(?: previa)? no (?:es )?(?:necesaria|requerida|imprescindible)",
    r"primer empleo",
    r"primera experiencia (?:laboral|profesional)",
    rf"\bno {_KIND_EN}experience(?: (?:is )?(?:required|needed|necessary))?\b{_NOT_WITH_EN}",
    r"experience(?: is)? not (?:required|needed|necessary)",
    rf"without (?:(?:prior|previous|professional|work) )*experience\b{_NOT_WITH_EN}",
    rf"(?:don'?t|don’t|do not) need (?:any )?(?:(?:prior|previous) )?experience\b{_NOT_WITH_EN}",
    r"\bfirst job\b(?! (?:will|is|was|would))",
]
_NO_EXPERIENCE = re.compile("|".join(_NO_EXPERIENCE_PATTERNS), re.I)
_NEGATED = re.compile(
    r"(?:abstenerse|no (?:se )?(?:aceptan|admiten|consideran)|will not|cannot|not consider)"
    r"[^.;]{0,60}$", re.I
)
_SUFFIX = re.compile(r"^\s*(?:de |of )?(?:[\w\-]+ ){0,2}?(?:experiencia|experience)\b", re.I)


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    low: float  # años
    high: float  # años (igual que `low` si no es un rango)
    optional: bool  # «valorable», «nice to have»: no es un requisito
    snippet: str


def _to_number(token: str) -> float:
    token = token.lower()
    word = _NUM_WORDS.get(token)
    return float(word if word is not None else token.replace(",", "."))


def _sentence(line: str, start: int, end: int) -> tuple[str, str]:
    """Trozos de la frase que quedan antes y después de la mención."""
    before = _SENTENCE_END.split(line[:start])[-1]
    rest = line[end:]
    skip = 1 if rest.startswith(".") else 0  # "yrs."
    return before, rest[:skip] + _SENTENCE_END.split(rest[skip:])[0]


def _only_marker(clause: str) -> bool:
    """¿El trozo es solo «deseable», «preferred but not required»…?"""
    rest, found = re.subn(r"(?:" + _SOFT.pattern + r")\w*", " ", clause, flags=re.I)
    return bool(found) and not re.search(r"\w", _FILLER.sub(" ", rest))


def _is_optional(before: str, after: str) -> bool:
    """¿El «valorable»/«preferred» de la frase se refiere a los años pedidos?

    Cuenta si va en el mismo inciso que la cifra, o solo en uno aparte («, deseable»). En
    «3 años como ingeniero, preferiblemente en medios» matiza el sector: los años se exigen.
    """
    if _SOFT_LABEL.search(before):  # «Valorable: …»
        return True
    *earlier, own_before = _CLAUSE.split(before[-60:])
    own_after, *later = _CLAUSE.split(after)
    return bool(
        _SOFT.search(own_before)
        or _SOFT.search(_HEDGE_DETAIL.sub(" ", own_after))
        or (earlier and _only_marker(earlier[-1]))
        or any(_only_marker(c) for c in later)
    )


def _years(m: re.Match[str]) -> tuple[float, float, bool]:
    """(mínimo, máximo, ¿estaba en meses?) de una cantidad, siempre en años."""
    low = _to_number(m["lo"])
    high = max(low, _to_number(m["hi"])) if m["hi"] else low
    months = m["unit"].lower().startswith(("mes", "month"))
    if months:
        return low / 12, high / 12, True
    return low, high, False


def _is_other_figure(low: float, before: str, after: str) -> bool:
    """¿La cifra habla de otra cosa (contrato, estudios, edad, historia de la empresa)?"""
    return bool(
        low > _MAX_PLAUSIBLE_YEARS
        or _NOT_BEFORE.search(before)
        or _NOT_AFTER.search(after)
        or _COMPANY.search(before)
    )


def _asks_for_experience(
    line: str, m: re.Match[str], before: str, after: str, section: str, months: bool
) -> bool:
    """¿La cifra es experiencia pedida? Basta una de estas pistas."""
    if _EXPERIENCE.search(f"{before} {after}"):  # «años de experiencia», «working with»
        return True
    marked = bool(m["plus"]) or "+" in m.group(0) or bool(_MINIMUM.search(before))
    if not months and (section in (sections.REQUIREMENTS, sections.NICE) or marked):
        return True  # «3+ years» o una cifra en el apartado de requisitos
    if not months and _CANDIDATE.search(before):  # «el candidato tendrá 6 años en Java»
        return True
    rest = re.sub(r"[\W_]+", "", line[: m.start()] + line[m.end() :])
    return len(rest) < 12  # la línea es poco más que la cifra


def year_mentions(line: str, section: str = sections.ABOUT) -> list[Mention]:
    """Cantidades de experiencia pedidas en una línea."""
    if section == sections.BENEFITS:
        return []
    out = []
    for m in _AMOUNT.finditer(line):
        low, high, months = _years(m)
        before, after = _sentence(line, m.start(), m.end())
        if _is_other_figure(low, before, after):
            continue
        if not _asks_for_experience(line, m, before, after, section, months):
            continue
        optional = section == sections.NICE or _is_optional(before, after)
        suffix = _SUFFIX.match(line[m.end():])
        end = m.end() + (suffix.end() if suffix else 0)
        snippet = re.sub(r"\s+", " ", line[max(0, m.start() - 25): end + 30]).strip()
        out.append(Mention(m.start(), end, low, high, optional, snippet))
    return out


def no_experience_mentions(line: str) -> list[tuple[int, int, str]]:
    """(inicio, fin, texto) de las frases que dicen expresamente que no hace falta."""
    return [
        (m.start(), m.end(), m.group(0))
        for m in _NO_EXPERIENCE.finditer(line)
        if not _NEGATED.search(line[: m.start()])
    ]


_JUNIOR_PATTERNS = [
    r"juniors?", r"jr\b\.?", r"entry[- ]level",
    r"reci[eé]n (?:titulad|graduad|licenciad)[oa](?:/a)?s?", r"titulad[oa]s recientes",
    r"new grad(?:uate)?s?", r"recent graduates?",
    r"becari[oa](?:/a)?s?", r"trainee(?:s|ship)?",
    # «intern» suelto sale en textos ajenos al puesto («during an internship»): con contexto.
    r"(?:this(?: is)?(?: an?)?|looking for an?|hiring an?|seeking an?) (?:[\w\-]+ ){0,2}?"
    r"intern(?:ship)?",
    r"intern(?:ship)? (?:position|role|opportunity)",
    # «prácticas» solo cuando es el tipo de puesto, no «buenas prácticas».
    r"(?:estudiante|alumn[oa]|desarrollador[a]?|programador[a]?|contrato|incorporaci[oó]n) en "
    r"pr[aá]cticas",
    r"(?:beca|contrato|convenio|puesto|oferta|programa|per[ií]odo) de pr[aá]cticas",
    r"(?<!buenas )(?<!mejores )pr[aá]cticas "
    r"(?:profesionales|(?:no )?remuneradas|(?:extra)?curriculares|de (?:fp|empresa|verano))",
    r"beca (?:remunerada|de colaboraci[oó]n)",
]
_JUNIOR = re.compile(r"\b(?:" + "|".join(_JUNIOR_PATTERNS) + r")(?!\w)", re.I)
# «Mentorizarás a perfiles junior», «de junior a senior»: no es el nivel del puesto.
_NOT_THE_ROLE = re.compile(
    r"(?:\b(?:mentor\w*|coach\w*|guid(?:e|es|ing)|gui(?:ar|ar[aá]s|ando)|supervis\w*|"
    r"acompañ\w*|ense[ñn]\w*|formar(?:[aá]s)? a|formaci[oó]n (?:de|a)|"
    r"lead(?:ing)?|lider\w*|help(?:ing)?|"
    r"support(?:ing)?|apoy(?:ar|ar[aá]s|ando))\b[^.;]{0,40}|"
    r"\b(?:from|desde)\s+(?:\w+\s+){0,2}|"
    r"\b(?:previous|prior|past|excluding|including|manag(?:e|ing))\s+(?:\w+\s+)?|"
    r"\b(?:not (?:a|an)|no (?:es|buscamos)(?: un| una)?(?: perfil| puesto| posici[oó]n)?)\s*)$",
    re.I,
)
_NOT_THE_ROLE_AFTER = re.compile(
    r"^\s*(?:(?:to|hasta|a) (?:senior|lead)\b|colleagues|team ?members|teammates|experience\b)",
    re.I,
)


def junior_mentions(line: str) -> list[tuple[int, int, str]]:
    """(inicio, fin, texto) de «junior», «entry level», «recién titulado», «becario»,
    «prácticas», «intern» o «trainee» referidos al puesto."""
    return [
        (m.start(), m.end(), m.group(0))
        for m in _JUNIOR.finditer(line)
        if not _NOT_THE_ROLE.search(line[: m.start()])
        and not _NOT_THE_ROLE_AFTER.search(line[m.end():])
    ]


@dataclass(frozen=True)
class Requirement:
    years: Mention | None  # la exigencia más alta (por el límite superior)
    none_needed: str | None  # frase «sin experiencia», si la hay
    junior: str | None = None  # «junior», «entry level», «recién titulado»


def scan(text: str, *, section: str | None = None) -> Requirement:
    """Resume lo que exige un texto. `section` fuerza el apartado (para el título)."""
    lines = (
        [(text, section)] if section
        else [(x.text, x.section) for x in sections.iter_lines(text) if not x.is_heading]
    )  # fmt: skip
    best: Mention | None = None
    none_needed: str | None = None
    junior: str | None = None
    for line, where in lines:
        if junior is None and where != sections.BENEFITS:
            named = junior_mentions(line)
            if named:
                junior = named[0][2]
        for hit in year_mentions(line, where or sections.ABOUT):
            if not hit.optional and (best is None or hit.high > best.high):
                best = hit
        if none_needed is None:
            found = no_experience_mentions(line)
            if found:
                none_needed = found[0][2]
    return Requirement(best, none_needed, junior)
