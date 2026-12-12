"""Detección de tecnologías conocidas (tech_aliases) en texto libre."""

from __future__ import annotations

import re
from functools import lru_cache

from jobhunter.cv.aliases import TechAliases, norm_key

# Detección de tecnologías en texto libre (solo sin análisis LLM). Se excluyen nombres
# ambiguos en prosa ("Go", "C", "Express", "Elastic"…).
_TEXT_SCAN_SKIP = frozenset({
    "c", "r", "go", "rn", "ef", "ts", "js", "elastic", "express", "oracle", "typer", "kube",
    "torch", "swift", "jinja", "node", "rails", "spring", "json", "xml", "dart", "rest",
})  # fmt: skip


TechPatterns = tuple[tuple[str, tuple[re.Pattern[str], ...]], ...]


@lru_cache(maxsize=8)
def _tech_patterns(items: tuple[tuple[str, tuple[str, ...]], ...]) -> TechPatterns:
    pats = []
    for canonical, names in items:
        forms = []
        for n in (canonical, *names):
            if norm_key(n) in _TEXT_SCAN_SKIP or len(n) < 2:
                continue
            esc = re.escape(n).replace(r"\ ", r"[\s\-]?")
            forms.append((esc, n.isupper()))  # SQL, PHP, AWS…: solo en mayúsculas
        if not forms:
            continue
        sensitive = "|".join(f for f, s in forms if s)
        insensitive = "|".join(f for f, s in forms if not s)
        bound_l, bound_r = r"(?<![\w+#.])", r"(?![\w+#]|\.\w)"
        parts = []
        if sensitive:
            parts.append(re.compile(f"{bound_l}(?:{sensitive}){bound_r}"))
        if insensitive:
            parts.append(re.compile(f"{bound_l}(?:{insensitive}){bound_r}", re.I))
        pats.append((canonical, tuple(parts)))
    return tuple(pats)


def _patterns_for(aliases: TechAliases) -> TechPatterns:
    return _tech_patterns(tuple(sorted((c, tuple(a)) for c, a in aliases.canonical.items())))


def technology_spans(aliases: TechAliases, text: str) -> list[tuple[int, int]]:
    """Posiciones de las tecnologías reconocidas (para resaltarlas)."""
    return [m.span() for _, parts in _patterns_for(aliases) for p in parts
            for m in p.finditer(text)]  # fmt: skip


def detect_technologies(aliases: TechAliases, text: str) -> list[str]:
    found = []
    for canonical, parts in _patterns_for(aliases):
        if any(p.search(text) for p in parts):
            found.append(canonical)
    return found
