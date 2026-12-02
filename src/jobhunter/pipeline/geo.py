"""Límite geográfico: solo Europa. Detecta ofertas que exigen estar/residir fuera de Europa.

Dos fuentes de señal, ambas deterministas:
- campos estructurados (ubicación, código de país, ubicación según el análisis);
- el texto de la oferta, con frases de restricción («debes residir en Chile», «must be based
  in the US», «Ubicación: Bogotá») cuando la API no trae ubicación.

Es una marca, no un borrado: la oferta queda como no relevante con el motivo visible.
Si la misma frase menciona también Europa/España, no se marca (p. ej. «US or Europe»).
"""

from __future__ import annotations

import re
import unicodedata

# Países/regiones/ciudades fuera de Europa (plegados a ASCII, minúsculas). Turquía, Rusia,
# Georgia, Armenia… se dejan fuera a propósito: son ambiguos.
_NON_EUROPE = (
    # América
    "united states", "estados unidos", "eeuu", "ee.uu", "canada", "mexico",
    "brazil", "brasil", "argentina", "chile", "colombia", "peru", "uruguay", "paraguay",
    "bolivia", "ecuador", "venezuela", "costa rica", "panama", "guatemala", "honduras",
    "el salvador", "nicaragua", "dominican republic", "republica dominicana", "puerto rico",
    "cuba", "latam", "latin america", "latinoamerica", "america latina", "north america",
    "norteamerica", "south america", "sudamerica", "americas", "new york", "san francisco",
    "los angeles", "seattle", "austin", "boston", "chicago", "toronto", "vancouver",
    "montreal", "bogota", "medellin", "santiago de chile", "buenos aires", "lima",
    "sao paulo", "mexico city", "ciudad de mexico", "montevideo", "quito", "caracas",
    "san jose, costa rica", "guadalajara", "monterrey",
    # Asia / Oceanía
    "apac", "asia", "india", "china", "japan", "japon", "singapore", "singapur", "australia",
    "new zealand", "nueva zelanda", "philippines", "filipinas", "vietnam", "indonesia",
    "malaysia", "malasia", "thailand", "tailandia", "hong kong", "korea", "taiwan",
    "pakistan", "bangladesh", "sri lanka", "bangalore", "bengaluru", "mumbai", "delhi",
    "hyderabad", "pune", "chennai", "sydney", "melbourne", "tokyo", "manila", "jakarta",
    # Oriente Medio / África
    "middle east", "oriente medio", "uae", "united arab emirates", "emiratos", "dubai",
    "abu dhabi", "saudi arabia", "arabia saudi", "qatar", "israel", "tel aviv", "egypt",
    "egipto", "south africa", "sudafrica", "nigeria", "kenya", "kenia", "ghana", "africa",
    "morocco", "marruecos", "nairobi", "cape town", "cairo",
)  # fmt: skip

# Marcadores de Europa: si aparecen junto a un lugar no europeo, la oferta admite Europa.
_EUROPE_WORDS = (
    "europe", "europa", "european", "europeo", "europea", "eu", "emea", "cet", "cest", "eea",
    "spain", "espana", "madrid", "barcelona", "valencia", "murcia", "sevilla", "bilbao",
    "malaga", "zaragoza", "germany", "alemania", "berlin", "munich", "france", "francia",
    "paris", "portugal", "lisbon", "lisboa", "porto", "italy", "italia", "milan", "rome",
    "netherlands", "paises bajos", "holanda", "amsterdam", "belgium", "belgica", "ireland",
    "irlanda", "dublin", "uk", "united kingdom", "reino unido", "london", "londres",
    "poland", "polonia", "warsaw", "sweden", "suecia", "stockholm", "denmark", "dinamarca",
    "copenhagen", "norway", "noruega", "finland", "finlandia", "helsinki", "austria",
    "vienna", "switzerland", "suiza", "zurich", "czech", "prague", "romania", "rumania",
    "bucharest", "greece", "grecia", "athens", "hungary", "hungria", "budapest", "bulgaria",
    "croatia", "croacia", "estonia", "latvia", "lithuania", "luxembourg", "luxemburgo",
    "ukraine", "serbia", "slovakia", "slovenia", "malta", "cyprus", "chipre", "iceland",
    "worldwide", "anywhere in the world", "global",
)  # fmt: skip

# Códigos ISO-3166 alfa-2 de países europeos (ES incluido; TR/RU/GE/AM/AZ/KZ no cuentan).
EUROPE_CODES = frozenset({
    "AD", "AL", "AT", "AX", "BA", "BE", "BG", "BY", "CH", "CY", "CZ", "DE", "DK", "EE", "ES",
    "FI", "FO", "FR", "GB", "GG", "GI", "GR", "HR", "HU", "IE", "IM", "IS", "IT", "JE", "LI",
    "LT", "LU", "LV", "MC", "MD", "ME", "MK", "MT", "NL", "NO", "PL", "PT", "RO", "RS", "SE",
    "SI", "SJ", "SK", "SM", "UA", "VA", "XK", "UK", "EU",
})


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


def _alt(words: tuple[str, ...]) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_PLACE = rf"(?<![a-z0-9])(?:{_alt(_NON_EUROPE)})(?![a-z0-9])"
_EUROPE = re.compile(rf"(?<![a-z0-9])(?:{_alt(_EUROPE_WORDS)})(?![a-z0-9])")
_PLACE_RE = re.compile(_PLACE)
# «US» / «U.S.» solo cuentan como país en mayúsculas y en campos cortos (título/ubicación).
_US_RE = re.compile(r"(?<![A-Za-z])(?:US|U\.S\.|U\.S\.A\.|USA)(?![A-Za-z])")

_RESTRICT = (
    r"(?:residir|residen(?:te|tes|cia)|resid(?:e|es|ing|ent|ents)|vivir|vives|viviendo|"
    r"radicad[oa]s?|domiciliad[oa]s?|ubicad[oa]s?|located|based|living|live|lives|"
    r"authori[sz]ed to work|authori[sz]ation|eligible to work|work permit|permiso de trabajo|"
    r"right to work|candidates? (?:from|in|based)|candidatos? (?:de|en|desde)|hiring (?:in|from)|"
    r"contratamos (?:en|desde)|available (?:in|only in)|disponible (?:en|solo en)|"
    r"nacionalidad|ciudadan[ia]+|citizens?|work from|trabajar desde|trabajo desde|"
    r"must be in|debes estar en|estar en)"
)
_AFTER = r"(?:residents?|residentes|based|only|citizens?|solamente|unicamente|exclusivamente)"
_RESTRICT_RE = re.compile(rf"(?<![a-z]){_RESTRICT}\b[^.\n;]{{0,70}}?({_PLACE})")
_AFTER_RE = re.compile(rf"({_PLACE})[^.\n;]{{0,25}}?\b{_AFTER}\b")
_LABEL_RE = re.compile(
    rf"(?:ubicacion|location|localizacion|lugar|pais|country|sede|oficina|office)\s*[:\-]\s*"
    rf"[^\n]{{0,50}}?({_PLACE})"
)


def _has_europe(s: str) -> bool:
    return bool(_EUROPE.search(s))


def place_outside_europe(field: str | None) -> str | None:
    """Lugar no europeo en un campo corto (ubicación, título), o None."""
    if not field or not field.strip():
        return None
    folded = _fold(field)
    m = _PLACE_RE.search(folded)
    place = m.group(0) if m else None
    if place is None:
        um = _US_RE.search(field)
        place = um.group(0) if um else None
    if place is None or _has_europe(folded):
        return None
    return place


def code_outside_europe(code: str | None) -> str | None:
    c = (code or "").strip().upper()
    if len(c) == 2 and c not in EUROPE_CODES:
        return c
    return None


def restriction_in_text(text: str | None, max_chars: int = 6000) -> str | None:
    """Frase del texto que exige estar/residir fuera de Europa; None si no hay ninguna."""
    if not text:
        return None
    folded = _fold(text[:max_chars])
    for rx in (_RESTRICT_RE, _AFTER_RE, _LABEL_RE):
        for m in rx.finditer(folded):
            if _has_europe(m.group(0)):
                continue
            return m.group(m.lastindex or 0)
    return None


# Tableros cuyo público es sobre todo no europeo (Get on Board = Latinoamérica): si no dicen
# dónde está la oferta ni mencionan Europa, no se da por buena.
LATAM_BOARDS = frozenset({"getonbrd"})
_GENERIC_LOC = re.compile(
    r"\b(?:remote|remoto|remota|fully|full|100\s*%|worldwide|anywhere|global|home|based|only|"
    r"work|from|teletrabajo)\b|[-–,;/|()\s]", re.I
)  # fmt: skip


def _generic_location(location: str | None) -> bool:
    return not location or not _GENERIC_LOC.sub("", location).strip()


def outside_europe(
    *,
    location: str | None = None,
    country_code: str | None = None,
    title: str | None = None,
    text: str | None = None,
    extra_location: str | None = None,
    source: str | None = None,
) -> str | None:
    """Motivo legible si la oferta exige estar fuera de Europa; None si encaja."""
    for label, value in (("ubicación", location), ("ubicación (análisis)", extra_location)):
        if (p := place_outside_europe(value)) is not None:
            return f"{label} fuera de Europa («{p}»)"
    if (c := code_outside_europe(country_code)) is not None and not (
        location and _has_europe(_fold(location))
    ):
        return f"país fuera de Europa ({c})"
    if (p := place_outside_europe(title)) is not None:
        return f"título con ubicación fuera de Europa («{p}»)"
    # Si la API ya sitúa la oferta en Europa, manda ese dato (la descripción de una oferta de
    # Dublín puede citar «New York» como otra oficina).
    if location and _has_europe(_fold(location)):
        return None
    if (p := restriction_in_text(text)) is not None:
        return f"la descripción exige estar en «{p}» (fuera de Europa)"
    if _generic_location(location) and text:
        head = _fold(text[:3000])
        if not _has_europe(head):
            if (m := _PLACE_RE.search(head)) is not None:
                return f"solo menciona lugares fuera de Europa («{m.group(0)}»)"
            if source in LATAM_BOARDS:
                return f"sin ubicación ni mención a Europa (fuente {source}, sobre todo LatAm)"
    return None
