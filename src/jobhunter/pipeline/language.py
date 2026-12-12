"""Idiomas: nombre → código, nivel comparable y detección del idioma de un texto."""

from __future__ import annotations

import re

from jobhunter.text import fold

# Niveles de idioma comparables (0 = desconocido).
_LEVELS = (
    (6, r"nativ|native|bilingu|mother tongue|lengua materna|\bc2\b|proficien"),
    (5, r"\bc1\b|alto|advanced|fluent|fluid|fluency|avanzad"),
    (4, r"\bb2\b|upper|professional|profesional|intermedio[- ]alto|good|bueno|buen"),
    (3, r"\bb1\b|intermedi|medio|conversacional|conversational|working"),
    (2, r"\ba2\b|basic|basico|elemental|lectura|reading|tecnico|technical"),
    (1, r"\ba1\b"),
)
_LANG_CODES = {
    "es": ("es", "espanol", "spanish", "castellano", "castilian", "espagnol", "spanisch"),
    "en": ("en", "ingles", "english", "anglais", "englisch"),
    "ca": ("ca", "catalan", "catala", "valenciano"),
    "de": ("de", "aleman", "german", "deutsch", "allemand"),
    "fr": ("fr", "frances", "french", "francais", "franzosisch"),
    "pt": ("pt", "portugues", "portuguese"),
    "it": ("it", "italiano", "italian"),
    "nl": ("nl", "neerlandes", "holandes", "dutch", "nederlands"),
    "ar": ("ar", "arabe", "arabic"),
    "eu": ("eu", "euskera", "basque", "vasco"),
    "gl": ("gl", "gallego", "galician"),
}
LANG_NAMES_ES = {
    "es": "español", "en": "inglés", "ca": "catalán", "de": "alemán", "fr": "francés",
    "pt": "portugués", "it": "italiano", "nl": "neerlandés", "ar": "árabe", "eu": "euskera",
    "gl": "gallego",
}  # fmt: skip


def lang_code(name: str) -> str | None:
    f = fold(name).strip()
    for code, names in _LANG_CODES.items():
        if f in names or any(re.search(rf"\b{n}\b", f) for n in names if len(n) > 2):
            return code
    return None


def lang_level(level: str | None) -> int:
    f = fold(level or "")
    for rank, pattern in _LEVELS:
        if re.search(pattern, f):
            return rank
    return 0


# --------------------------------------------------------------------------- idioma del texto

_STOPWORDS = {
    "es": ("el", "la", "los", "las", "de", "del", "y", "en", "con", "para", "por", "que",
           "una", "un", "experiencia", "equipo", "trabajo", "desarrollo"),
    "en": ("the", "and", "of", "to", "in", "with", "for", "you", "we", "our", "will",
           "experience", "team", "work", "are"),
    "de": ("der", "die", "das", "und", "mit", "für", "wir", "sie", "ist", "eine", "ein",
           "erfahrung", "kenntnisse", "bei", "auf"),
    "fr": ("le", "les", "des", "et", "est", "une", "pour", "avec", "nous", "vous", "dans",
           "expérience", "équipe", "sur"),
    "pt": ("os", "as", "do", "da", "e", "em", "com", "para", "uma", "voce", "você",
           "experiência", "equipe", "não"),
    "it": ("il", "gli", "della", "e", "con", "per", "una", "che", "siamo", "esperienza",
           "lavoro", "nostro"),
    "nl": ("het", "een", "en", "van", "met", "voor", "wij", "jij", "je", "ervaring", "werk"),
}  # fmt: skip
_WORD = re.compile(r"[a-zà-ÿ]+", re.I)


def detect_language(text: str) -> str | None:
    """Idioma predominante por palabras frecuentes; None si hay poco texto o empate."""
    words = [w.lower() for w in _WORD.findall(text[:5000])]
    if len(words) < 30:
        return None
    counts = {lang: 0 for lang in _STOPWORDS}
    sets = {lang: frozenset(ws) for lang, ws in _STOPWORDS.items()}
    for w in words:
        for lang, ws in sets.items():
            if w in ws:
                counts[lang] += 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    (top, n1), (_, n2) = ranked[0], ranked[1]
    if n1 < 5 or n1 < n2 * 1.3:
        return None
    return top
