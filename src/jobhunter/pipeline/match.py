"""Puntuación 0–100 explicable de una oferta frente a mi perfil y CV maestro.

Funciones puras (sin BD ni LLM): mismo input → misma puntuación y mismo desglose.
Orden de coste:
1. Filtros duros (`hard_filter`): inactiva, duplicada, rol/ubicación/modalidad fuera de perfil,
   `roles_exclude_title`, seniority excluida, idioma de la oferta, modalidad según el LLM.
2. Componentes (`score_job`), cada uno 0..1 con texto legible:
   skills (must-have / nice-to-have con alias), embedding (similitud CV↔oferta, la calcula
   quien llama), seniority, location, language, salary.
   Los componentes sin datos no cuentan: su peso se reparte entre los demás.
3. Multiplicadores: oferta genérica/spam (LLM), tecnología de `stack_avoid` obligatoria.
Sin análisis LLM (`req=None`) se usan reglas: tecnologías detectadas en el texto, años por
regex e idioma por palabras frecuentes. Sirve para preordenar qué ofertas analizar.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal

from jobhunter.config import Candidate, MatchingConfig, Search
from jobhunter.cv.aliases import TechAliases, norm_key
from jobhunter.pipeline.junior_filter import required_years
from jobhunter.pipeline.normalize import is_spain
from jobhunter.pipeline.requirements import JobRequirements

BREAKDOWN_VERSION = 1
COMPONENTS = ("skills", "embedding", "seniority", "location", "language", "salary")


def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


def _has_word(haystack_folded: str, needle: str) -> bool:
    n = re.escape(fold(needle).strip())
    return bool(n) and bool(re.search(rf"(?<![a-z0-9]){n}(?![a-z0-9])", haystack_folded))


# --------------------------------------------------------------------------- entradas


@dataclass(frozen=True)
class JobView:
    """Lo que el scoring necesita de una fila `jobs` (inmutable, fácil de construir en tests)."""

    id: int
    title: str
    company: str
    location: str | None = None
    remote_type: str = "unknown"
    description: str = ""
    seniority: str = "unknown"
    seniority_reason: str = ""
    is_active: bool = True
    is_relevant: bool = True
    relevance_reason: str = ""
    is_duplicate: bool = False
    country_code: str | None = None

    @classmethod
    def from_job(cls, job: Any) -> JobView:
        meta = job.source_meta or {}
        return cls(
            id=job.id,
            title=job.title,
            company=job.company,
            location=job.location,
            remote_type=getattr(job.remote_type, "value", job.remote_type) or "unknown",
            description=job.description_text or "",
            seniority=getattr(job.seniority, "value", job.seniority) or "unknown",
            seniority_reason=job.seniority_reason or "",
            is_active=bool(job.is_active),
            is_relevant=bool(job.is_relevant),
            relevance_reason=job.relevance_reason or "",
            is_duplicate=job.duplicate_of_id is not None,
            country_code=meta.get("country_code"),
        )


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
_LANG_NAMES_ES = {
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


@dataclass(frozen=True)
class MatchContext:
    """Perfil + CV maestro preparados para puntuar (se construye una vez por ejecución)."""

    search: Search
    matching: MatchingConfig
    aliases: TechAliases
    # clave normalizada -> (nombre canónico, solo de formación)
    cv_skills: Mapping[str, tuple[str, bool]]
    # código de idioma -> nivel (0 = desconocido)
    languages: Mapping[str, int]
    home_city: str | None = None


def build_context(
    search: Search,
    matching: MatchingConfig,
    aliases: TechAliases,
    facts: Mapping[str, Any],
    candidate: Candidate | None = None,
) -> MatchContext:
    skills: dict[str, tuple[str, bool]] = {}
    for name, info in sorted((facts.get("technologies") or {}).items()):
        canonical = aliases.normalize(name)
        training = bool((info or {}).get("training_only"))
        skills[norm_key(canonical)] = (canonical, training)
    langs: dict[str, int] = {}
    entries = [(la.get("lang", ""), la.get("level")) for la in facts.get("languages") or []]
    if candidate is not None:
        entries += [(la.lang, la.level) for la in candidate.languages]
    for name, level in entries:
        code = lang_code(name or "")
        if code:
            langs[code] = max(langs.get(code, 0), lang_level(level) or 3)
    home = None
    if candidate is not None and candidate.location.strip():
        home = candidate.location.split(",")[0].strip() or None
    return MatchContext(search, matching, aliases, skills, langs, home)


# --------------------------------------------------------------------------- skills

# Familias: (nombre, miembros, requisito genérico, ¿otro miembro cuenta como "parecida"?).
# Un requisito genérico ("bases de datos relacionales") se cubre con cualquier miembro.
_FAMILIES: tuple[tuple[str, frozenset[str], re.Pattern[str], bool], ...] = (
    ("sql", frozenset({"SQL", "MySQL", "PostgreSQL", "MariaDB", "SQLite", "SQL Server",
                       "Oracle Database", "PL/SQL"}),
     re.compile(r"\b(sql|relational|relacional(es)?|bases? de datos|databases?|rdbms)\b"), True),
    ("js", frozenset({"JavaScript", "TypeScript"}), re.compile(r"\b(javascript|typescript)\b"),
     True),
    ("vcs", frozenset({"Git", "GitHub", "GitLab"}),
     re.compile(r"\b(version control|control de versiones|git)\b"), True),
    ("agile", frozenset({"Agile", "Scrum", "Kanban"}),
     re.compile(r"\b(agile|agil|scrum|kanban)\b"), True),
    ("jvm", frozenset({"Java", "Kotlin"}), re.compile(r"\bjvm\b"), True),
    ("oop", frozenset({"Java", "Python", "C#", "C++", "PHP", "Kotlin", "TypeScript", "Ruby"}),
     re.compile(r"\b(oop|poo|object[- ]oriented|orientad[ao]s? a objetos)\b"), False),
    # Fundamentos de programación: los cubre cualquier lenguaje que hayas usado de verdad.
    ("fundamentals", frozenset({"Python", "Java", "JavaScript", "TypeScript", "PHP", "C#", "C++",
                                "C", "Go", "Kotlin", "Ruby", "Swift", "Dart", "Rust"}),
     re.compile(r"\b(programming|programacion|coding|software (engineering|development)"
                r"|desarrollo de software|clean code|codigo limpio|data structures"
                r"|estructuras de datos|algorithms?|algoritmos?|problem[- ]solving"
                r"|resolucion de problemas|debugging|depuracion)\b"), False),
)  # fmt: skip

_SPLIT_ALTERNATIVES = re.compile(r"\s*(?:/|,|;|\bor\b|\bo\b|\by/o\b|\band/or\b)\s*", re.I)
_VERSION_SUFFIX = re.compile(r"\s*(?:v?\d+(?:\.\d+)*\+?|\d+\.x)\s*$", re.I)
_PARENS = re.compile(r"\s*\([^)]*\)")

SkillStatus = Literal["have", "training", "related", "missing"]


@dataclass(frozen=True)
class SkillMatch:
    requirement: str
    status: SkillStatus
    via: str | None = None  # skill del CV que la cubre

    def label(self) -> str:
        if self.status == "training":
            return f"{self.requirement} (formación)"
        if self.status == "related":
            return f"{self.requirement} (parecida: {self.via})"
        if self.status == "have" and self.via and norm_key(self.via) != norm_key(
            self.requirement
        ):
            return f"{self.requirement} ({self.via})"
        return self.requirement


def _canonical_candidates(aliases: TechAliases, name: str) -> list[str]:
    """Formas a probar: tal cual, sin paréntesis, sin versión."""
    out = []
    for v in (name, _PARENS.sub("", name), _VERSION_SUFFIX.sub("", _PARENS.sub("", name))):
        v = v.strip()
        if v and v not in out:
            out.append(v)
    return [aliases.normalize(v) for v in out]


def match_skill(ctx: MatchContext, requirement: str) -> SkillMatch:
    req = " ".join(requirement.split())
    alts = [a for a in _SPLIT_ALTERNATIVES.split(req) if a.strip()] or [req]
    if req not in alts:
        alts = [req, *alts]
    rank = {"have": 3, "training": 2, "related": 1, "missing": 0}
    best = SkillMatch(req, "missing")
    for alt in alts:
        for canonical in _canonical_candidates(ctx.aliases, alt):
            hit = ctx.cv_skills.get(norm_key(canonical))
            if hit:
                status: SkillStatus = "training" if hit[1] else "have"
                cand = SkillMatch(req, status, hit[0])
                if rank[cand.status] > rank[best.status]:
                    best = cand
        if best.status == "have":
            return best
    # Tecnologías conocidas dentro del texto ("modern JavaScript", "experience with React"),
    # salvo que el requisito ya sea una tecnología conocida ("GitHub Actions" no es "GitHub").
    known = any(ctx.aliases.is_known(c) for alt in alts
                for c in _canonical_candidates(ctx.aliases, alt))  # fmt: skip
    inside = [] if known else detect_technologies(ctx.aliases, req)
    for canonical in inside:
        hit = ctx.cv_skills.get(norm_key(canonical))
        if hit:
            cand = SkillMatch(req, "training" if hit[1] else "have", hit[0])
            if rank[cand.status] > rank[best.status]:
                best = cand
    if best.status != "missing":
        return best
    # Familias
    folded = fold(req)
    canon_all = {c for alt in alts for c in _canonical_candidates(ctx.aliases, alt)}
    canon_all.update(inside)
    for _, members, generic, allow_related in _FAMILIES:
        mine = sorted(
            name for name, training in ctx.cv_skills.values() if name in members and not training
        )
        if not mine:
            continue
        specific = (canon_all & members) - {"SQL"}  # "SQL" a secas es genérico
        if specific:
            if allow_related:
                return SkillMatch(req, "related", mine[0])
            continue
        if generic.search(folded):
            return SkillMatch(req, "have", mine[0])
    return best


def _credit(ctx: MatchContext, m: SkillMatch) -> float:
    return {
        "have": 1.0,
        "training": ctx.matching.training_credit,
        "related": ctx.matching.related_credit,
        "missing": 0.0,
    }[m.status]


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for i in items:
        k = norm_key(i)
        if i.strip() and k not in seen:
            seen.add(k)
            out.append(i.strip())
    return out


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


def detect_technologies(aliases: TechAliases, text: str) -> list[str]:
    items = tuple(sorted((c, tuple(a)) for c, a in aliases.canonical.items()))
    found = []
    for canonical, parts in _tech_patterns(items):
        if any(p.search(text) for p in parts):
            found.append(canonical)
    return found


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


# --------------------------------------------------------------------------- resultado


@dataclass
class Component:
    value: float | None  # None = sin datos (no cuenta)
    text: str
    short: str = ""

    def as_dict(self, weight: float) -> dict[str, Any]:
        v = None if self.value is None else round(self.value, 4)
        return {"value": v, "weight": weight, "text": self.text}


@dataclass
class MatchResult:
    job_id: int
    excluded: list[str] = field(default_factory=list)
    score: float | None = None
    components: dict[str, Component] = field(default_factory=dict)
    multipliers: list[tuple[float, str]] = field(default_factory=list)
    must: list[SkillMatch] = field(default_factory=list)
    nice: list[SkillMatch] = field(default_factory=list)
    analyzed: bool = False
    effective_seniority: str = "unknown"
    short: str = ""
    summary: str = ""

    @property
    def passed(self) -> bool:
        return not self.excluded

    def breakdown(self, weights: Mapping[str, float]) -> dict[str, Any]:
        def skills(ms: list[SkillMatch]) -> dict[str, list[str]]:
            return {
                st: [m.label() for m in ms if m.status == st]
                for st in ("have", "training", "related", "missing")
            }

        return {
            "version": BREAKDOWN_VERSION,
            "score": self.score,
            "excluded": self.excluded,
            "analyzed": self.analyzed,
            "effective_seniority": self.effective_seniority,
            "summary": self.summary,
            "short": self.short,
            "components": {k: c.as_dict(weights.get(k, 0.0)) for k, c in self.components.items()},
            "missing_components": [k for k, c in self.components.items() if c.value is None],
            "multipliers": [{"factor": f, "reason": r} for f, r in self.multipliers],
            "must_have": skills(self.must),
            "nice_to_have": skills(self.nice),
        }


# --------------------------------------------------------------------------- filtros duros


def effective_seniority(job: JobView, req: JobRequirements | None) -> tuple[str, str]:
    if job.seniority != "unknown" or req is None or req.seniority == "unknown":
        return job.seniority, job.seniority_reason or "reglas"
    return req.seniority, "según el análisis LLM"


def offer_language(job: JobView, req: JobRequirements | None) -> str | None:
    if req is not None and req.offer_language in ("es", "en"):
        return req.offer_language
    return detect_language(f"{job.title}\n{job.description}")


def hard_filter(ctx: MatchContext, job: JobView, req: JobRequirements | None) -> list[str]:
    reasons = []
    if not job.is_active:
        reasons.append("oferta inactiva")
    if job.is_duplicate:
        reasons.append("duplicada de otra oferta")
    if not job.is_relevant:
        reasons.append(f"fuera de perfil: {job.relevance_reason or 'rol/ubicación'}")
    title = fold(job.title)
    for w in ctx.search.roles_exclude_title:
        if w.strip() and _has_word(title, w):
            reasons.append(f"el título contiene «{w}» (roles_exclude_title)")
            break
    level, _ = effective_seniority(job, req)
    if level in ctx.matching.hard_exclude_seniority:
        reasons.append(f"seniority {level}")
    lang = offer_language(job, req)
    if lang and lang not in ctx.search.languages_ok:
        reasons.append(f"oferta en {_LANG_NAMES_ES.get(lang, lang)} (languages_ok)")
    if (
        req is not None
        and job.remote_type == "unknown"
        and req.remote_type != "unknown"
        and req.remote_type not in ctx.search.work_modes_ok
    ):
        reasons.append(f"modalidad {req.remote_type} (según el análisis) no está en work_modes_ok")
    return reasons


# --------------------------------------------------------------------------- componentes


def _fmt_list(items: list[str], limit: int = 5) -> str:
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" y {len(items) - limit} más"


def skills_component(
    ctx: MatchContext, job: JobView, req: JobRequirements | None
) -> tuple[Component, list[SkillMatch], list[SkillMatch]]:
    preferred = {norm_key(ctx.aliases.normalize(s)) for s in ctx.search.stack_preferred}
    if req is not None:
        must_names = _dedupe(req.must_have_skills)
        must_keys = {norm_key(n) for n in must_names}
        nice_names = [n for n in _dedupe(req.nice_to_have_skills) if norm_key(n) not in must_keys]
    else:
        must_names = detect_technologies(ctx.aliases, f"{job.title}\n{job.description}")
        nice_names = []
    must = [match_skill(ctx, n) for n in must_names]
    nice = [match_skill(ctx, n) for n in nice_names]
    if not must and not nice:
        text = "La oferta no menciona tecnologías concretas."
        return Component(None, text, "sin tecnologías"), must, nice

    def cov(ms: list[SkillMatch]) -> float | None:
        return sum(_credit(ctx, m) for m in ms) / len(ms) if ms else None

    cm, cn = cov(must), cov(nice)
    if cm is not None and cn is not None:
        share = ctx.matching.must_have_share
        value = share * cm + (1 - share) * cn
    else:
        value = cm if cm is not None else cn
    assert value is not None

    def describe(ms: list[SkillMatch], label: str) -> str:
        have = sum(m.status == "have" for m in ms)
        partial = [m.label() for m in ms if m.status in ("training", "related")]
        missing = [m.requirement for m in ms if m.status == "missing"]
        s = f"Cubres {have}/{len(ms)} {label}"
        if partial:
            s += f"; parcial: {_fmt_list(partial)}"
        s += f"; te falta: {_fmt_list(missing)}" if missing else "; no te falta ninguna"
        return s

    parts = []
    label_must = "must-have" if req is not None else "tecnologías detectadas (sin análisis LLM)"
    if must:
        parts.append(describe(must, label_must))
    if nice:
        parts.append(describe(nice, "nice-to-have"))
    # Solo si la oferta pide esa tecnología (no si la cubre un requisito genérico).
    pref = sorted({
        c for m in [*must, *nice] if m.status == "have"
        for c in _canonical_candidates(ctx.aliases, m.requirement) if norm_key(c) in preferred
    })  # fmt: skip
    if pref:
        value = min(1.0, value + 0.05)
        parts.append(f"incluye tu stack preferido ({', '.join(pref)})")
    text = ". ".join(parts) + "."
    if must:
        have = sum(m.status == "have" for m in must)
        missing = [m.requirement for m in must if m.status == "missing"]
        short = f"{have}/{len(must)} {'must' if req is not None else 'tec.'}"
        if missing:
            short += f", falta {_fmt_list(missing, 3)}"
    else:
        short = f"nice {sum(m.status == 'have' for m in nice)}/{len(nice)}"
    return Component(value, text, short), must, nice


_LEVEL_SCORE = {"junior": 1.0, "unknown": 0.7, "mid": 0.3, "senior": 0.0}


def _years_score(years: int, max_years: int) -> float:
    if years <= max_years:
        return 1.0
    if years == max_years + 1:
        return 0.6
    if years <= 3:
        return 0.35
    if years <= 4:
        return 0.2
    return 0.0


def seniority_component(ctx: MatchContext, job: JobView, req: JobRequirements | None) -> Component:
    level, why = effective_seniority(job, req)
    value = _LEVEL_SCORE.get(level, 0.7)
    text = f"Nivel {level} ({why})"
    years: int | None = None
    if req is not None:
        years = req.min_years_experience
    else:
        ym = required_years(job.description)
        years = ym.years if ym else None
    if years is not None:
        mx = ctx.search.max_years_required
        value = min(value, _years_score(years, mx))
        text += f"; pide {years} año(s) de experiencia (tu máximo: {mx})"
    return Component(value, text + ".", level if years is None else f"{level}, {years}a")


def location_component(ctx: MatchContext, job: JobView, req: JobRequirements | None) -> Component:
    mode = job.remote_type
    if mode == "unknown" and req is not None:
        mode = req.remote_type
    # La fuente a veces solo dice "Spain" y el texto concreta la ciudad: se miran ambas.
    parts = [p for p in (job.location, req.location if req is not None else None) if p]
    loc = " / ".join(dict.fromkeys(parts))
    floc = fold(loc)
    home = ctx.home_city
    in_home = bool(home) and _has_word(floc, home)
    city = next((c for c in ctx.search.locations.onsite_cities if _has_word(floc, c)), None)
    spain = is_spain(loc, job.country_code)
    names = {"remote": "remoto", "hybrid": "híbrido", "onsite": "presencial"}
    if mode == "remote":
        where = "desde España" if spain or not loc else f"«{loc}»"
        return Component(1.0, f"Remoto {where}.", "remoto")
    if mode in ("hybrid", "onsite"):
        if in_home:
            return Component(1.0, f"{names[mode].capitalize()} en tu ciudad ({loc}).",
                             f"{names[mode]} {home}")  # fmt: skip
        if city:
            v = 0.75 if mode == "hybrid" else 0.6
            return Component(v, f"{names[mode].capitalize()} en {city}: fuera de tu ciudad.",
                             f"{names[mode]} {city}")  # fmt: skip
        v = 0.5 if spain else 0.4
        return Component(v, f"{names[mode].capitalize()} en «{loc or '?'}».", names[mode])
    # modalidad desconocida
    if in_home:
        return Component(0.8, f"En tu ciudad ({loc}); modalidad sin confirmar.", f"{home} (¿modo?)")
    if city:
        return Component(0.6, f"En {city}; modalidad sin confirmar.", f"{city} (¿modo?)")
    if not loc:
        return Component(0.5, "Ubicación y modalidad sin especificar.", "¿ubicación?")
    return Component(0.5, f"«{loc}»; modalidad sin confirmar.", f"{loc[:20]} (¿modo?)")


_OPTIONAL_LANG = re.compile(r"valorabl|deseabl|plus|nice|prefer|bonus|opcional")


def language_component(ctx: MatchContext, job: JobView, req: JobRequirements | None) -> Component:
    lang = offer_language(job, req)
    lang_name = _LANG_NAMES_ES.get(lang or "", lang or "idioma no detectado")
    value = 1.0 if lang is None or lang in ctx.search.languages_ok else 0.0
    notes = [f"Oferta en {lang_name}"]
    if req is not None:
        for sl in req.spoken_languages:
            code = lang_code(sl.lang)
            if code is None:
                continue
            name = _LANG_NAMES_ES.get(code, sl.lang)
            mine = ctx.languages.get(code)
            need = lang_level(sl.level)
            optional = bool(_OPTIONAL_LANG.search(fold(sl.level or "")))
            if mine is None:
                value = min(value, 0.7) if optional else 0.0
                notes.append(f"piden {name}{f' ({sl.level})' if sl.level else ''} y no lo tienes")
            elif need and mine < need:
                value = min(value, 0.5)
                notes.append(f"piden {name} {sl.level}, tu nivel es menor")
            else:
                notes.append(f"{name}{f' {sl.level}' if sl.level else ''}: lo cumples")
    return Component(value, "; ".join(notes) + ".", lang or "?")


def salary_component(ctx: MatchContext, req: JobRequirements | None) -> Component:
    floor = ctx.search.min_salary_eur_year
    if floor is None:
        return Component(None, "Sin salario mínimo en tu perfil (min_salary_eur_year).")
    if req is None or (req.salary_min is None and req.salary_max is None):
        return Component(None, "La oferta no publica salario.")
    cur = (req.salary_currency or "EUR").upper()
    if cur not in ("EUR", "€"):
        return Component(None, f"Salario en {cur}: no se compara.")
    top = req.salary_max or req.salary_min or 0
    rng = "–".join(str(v) for v in (req.salary_min, req.salary_max) if v)
    if top >= floor:
        return Component(1.0, f"Salario {rng} € ≥ tu mínimo ({floor} €).", f"{rng}€")
    return Component(max(0.0, top / floor), f"Salario {rng} € < tu mínimo ({floor} €).", f"{rng}€")


def embedding_component(ctx: MatchContext, similarity: float | None) -> Component:
    if similarity is None:
        return Component(None, "Similitud CV↔oferta no disponible (embeddings).")
    lo, hi = ctx.matching.embedding_floor, ctx.matching.embedding_ceil
    value = min(1.0, max(0.0, (similarity - lo) / (hi - lo)))
    return Component(value, f"Similitud CV↔oferta {similarity:.2f} (escala {lo}–{hi}).",
                      f"sim {similarity:.2f}")  # fmt: skip


# --------------------------------------------------------------------------- puntuación


def score_job(
    ctx: MatchContext,
    job: JobView,
    req: JobRequirements | None = None,
    similarity: float | None = None,
) -> MatchResult:
    """Filtro duro + puntuación. Determinista: no depende de la hora ni del orden de llamada."""
    res = MatchResult(job_id=job.id, analyzed=req is not None)
    res.effective_seniority = effective_seniority(job, req)[0]
    res.excluded = hard_filter(ctx, job, req)
    if res.excluded:
        res.summary = "Descartada: " + "; ".join(res.excluded)
        res.short = res.excluded[0]
        return res

    skills, res.must, res.nice = skills_component(ctx, job, req)
    res.components = {
        "skills": skills,
        "embedding": embedding_component(ctx, similarity),
        "seniority": seniority_component(ctx, job, req),
        "location": location_component(ctx, job, req),
        "language": language_component(ctx, job, req),
        "salary": salary_component(ctx, req),
    }
    weights = ctx.matching.weights.model_dump()
    total_w = sum(weights[k] for k, c in res.components.items() if c.value is not None)
    base = (
        sum(weights[k] * c.value for k, c in res.components.items() if c.value is not None)
        / total_w
        if total_w > 0
        else 0.0
    )

    if req is not None and req.noise != "none":
        factor = (
            ctx.matching.noise_spam_factor if req.noise == "spam"
            else ctx.matching.noise_generic_factor
        )  # fmt: skip
        why = "spam" if req.noise == "spam" else "genérica"
        res.multipliers.append((factor, f"oferta {why}: {req.noise_reason or 'según el LLM'}"))
    avoid = {norm_key(ctx.aliases.normalize(s)): s for s in ctx.search.stack_avoid}
    must_keys = {norm_key(ctx.aliases.normalize(m.requirement)) for m in res.must}
    bad = sorted(avoid[k] for k in must_keys & set(avoid))
    if not bad:
        title = fold(job.title)
        bad = sorted(s for s in ctx.search.stack_avoid if _has_word(title, s))
    if bad:
        res.multipliers.append((ctx.matching.stack_avoid_factor,
                                f"pide tecnología a evitar: {', '.join(bad)}"))  # fmt: skip
    factor = 1.0
    for f, _ in res.multipliers:
        factor *= f
    res.score = round(100 * base * factor, 1)

    lines = [f"{k}: {c.text}" for k, c in res.components.items()]
    lines += [f"×{f:g}: {r}" for f, r in res.multipliers]
    res.summary = "\n".join(lines)
    bits = [skills.short, res.components["seniority"].short, res.components["location"].short]
    if res.multipliers:
        bits.append("⚠ " + res.multipliers[0][1].split(":")[0])
    if not res.analyzed:
        bits.append("sin analizar")
    res.short = " · ".join(b for b in bits if b)
    return res


def rank_key(res: MatchResult) -> tuple[float, int]:
    """Orden del ranking: puntuación desc, id asc (desempate estable)."""
    return (-(res.score or 0.0), res.job_id)
