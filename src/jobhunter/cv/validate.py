"""Validador anti-invención del CV adaptado (determinista, sin LLM). Ver docs/CV_TAILORING.md.

Reglas (`Violation.rule`):
- `tech`: toda tecnología mencionada debe estar en el elemento original (bullet) o en facts
  (resumen). Una de "formación" presentada como experiencia también es error.
- `unknown_term`: término con pinta técnica (GraphQL, K8s, Node.js, AWS…) que no existe en el
  CV maestro.
- `proper_noun`: nombre propio que no está en el CV maestro (error si viene de la oferta,
  aviso si no; en traducciones solo cuenta el de la oferta).
- `number`: cifras y porcentajes (y "tres", "cientos"…) presentes en el original.
- `years_claim`: "N años de experiencia" coherente con las fechas de la experiencia técnica.
- `offer_term`: un requisito de la oferta que NO tienes (no está en el maestro) aparece en el
  texto generado ("experience in data engineering").
- `role_inflation`: senior, lead, jefe, responsable de, experto, proficient, dominio… que no
  estén en el maestro.
- `entity`: empresa, cargo, centro, titulación, fechas, enlaces… idénticos al maestro por id.
- `placeholder`: [..], {{..}}, <..>, TODO, XXX, lorem ipsum.
- `length`: longitud máxima por elemento (y páginas tras el render, en `check_pages`).
Ningún mensaje incluye datos personales salvo el propio texto validado (va a report.json, local).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from jobhunter.cv.aliases import TechAliases, norm_key
from jobhunter.cv.facts import extract_numbers
from jobhunter.cv.schema import MasterCV, date_key, is_technical
from jobhunter.cv.tailored import TailoredCV, TText

Severity = Literal["error", "warning"]


def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


@dataclass
class Violation:
    rule: str
    path: str
    text: str
    reason: str
    severity: Severity = "error"

    def feedback(self) -> str:
        return f"- [{self.rule}] {self.reason}"


@dataclass
class ValidationReport:
    violations: list[Violation] = field(default_factory=list)

    @property
    def errors(self) -> list[Violation]:
        return [v for v in self.violations if v.severity == "error"]

    @property
    def warnings(self) -> list[Violation]:
        return [v for v in self.violations if v.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [asdict(v) for v in self.errors],
            "warnings": [asdict(v) for v in self.warnings],
        }


@dataclass(frozen=True)
class Limits:
    bullet_max_chars: int = 220
    summary_max_chars: int = 450
    max_pages: int = 1


@dataclass(frozen=True)
class Scope:
    """Contra qué se valida un texto: su original y lo que ese elemento puede mencionar."""

    kind: str  # summary | bullet | label | extra | category | description | detail | lang
    original: str
    allowed_tech: frozenset[str]  # canónicas
    allowed_numbers: frozenset[str]  # solo dígitos
    translated: bool = False


# --------------------------------------------------------------------------- patrones

_PLACEHOLDER_RE = re.compile(
    r"\[[^\]]{0,60}\]|\{\{.*?\}\}|<[^<>]{1,40}>|\b(?:TODO|TBD|XXX|FIXME)\b|lorem ipsum|\.\.\.\]",
    re.I,
)
# Términos con pinta técnica: CamelCase, mayúscula interna, sigla, letras+dígitos, + # o .js
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#.\-/]*[A-Za-z0-9+#]|[A-Za-z]")
_CAP_WORD_RE = re.compile(r"\b[A-ZÁÉÍÓÚÑÜ][a-záéíóúñüç]{2,}\b")
_NUMBER_WORDS = {
    "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "quince": 15, "veinte": 20,
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}  # fmt: skip
_QUANTIFIERS = ("decenas", "docenas", "cientos", "centenares", "miles", "millones", "dozens",
                "hundreds", "thousands", "millions", "multiples", "numerous", "numerosos",
                "numerosas")  # fmt: skip
_YEARS_RE = re.compile(
    r"(?:(\d+(?:[.,]\d+)?|un|una|one|a|an|" + "|".join(_NUMBER_WORDS) + r")\s*\+?\s*"
    r"(?:anos?|years?)\s*(?:de|of)\s*(?:experiencia|experience|professional experience))"
    r"|(?:experiencia (?:profesional )?de (\d+|un|una|" + "|".join(_NUMBER_WORDS) + r")\s*anos?)",
)
_ROLE_TERMS = (
    r"\bsenior\b", r"\bsr\b", r"\blead(?:er|ing|s)?\b", r"\bled\b", r"\blider", r"\bjef[ea]s?\b",
    r"\bhead of\b", r"\bmanager\b", r"\bgerente\b", r"\bdirector", r"\barquitect", r"\barchitect",
    r"\bexpert", r"\bresponsable de", r"\bin charge of\b", r"\bsupervis", r"\bmentor",
    r"\bcoordin", r"\bowner\b", r"\bstaff engineer\b", r"\bprincipal engineer\b", r"\btech lead",
    r"\bspecialist\b", r"\bespecialista\b", r"\bespeciali[sz]ad", r"\bspeciali[sz]ed\b",
    # nivel de dominio no respaldado
    r"\bproficien", r"\bdominio\b", r"\bextensive\b", r"\bamplia experiencia\b",
    r"\bsolid[ao]? experienc", r"\bstrong (?:experience|background|knowledge)\b",
    r"\bdeep (?:knowledge|experience)\b", r"\bavanzad[oa]s? conocimientos\b", r"\bseasoned\b",
)  # fmt: skip
_EXPERIENCE_WORDS = re.compile(
    r"experiencia|experience|experienced|profesional|professional|anos|years|trabaj|worked"
    r"|hands.on|practic|project|proyecto|exposure|used|usad|utiliz|built"
)
_TRAINING_WORDS = re.compile(
    r"formacion|training|trained|coursework|estudi|studies|studied|academic|academico|curso"
    r"|course|ciclo|degree|titulacion|aprendi|learn|familiar"
)
_MONTHS = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
    "setiembre", "octubre", "noviembre", "diciembre", "january", "february", "march", "april",
    "may", "june", "july", "august", "september", "october", "november", "december",
]  # fmt: skip
_BASE_WHITELIST = frozenset({
    *_MONTHS, "cv", "it", "ti", "ok", "i", "a", "id", "ids",
    # idiomas (como palabra suelta)
    "espanol", "spanish", "castellano", "ingles", "english", "arabe", "arabic", "frances",
    "french", "aleman", "german", "catalan", "valenciano", "portugues", "portuguese",
    "italiano", "italian", "chino", "chinese",
})  # fmt: skip
_SENTENCE_BOUNDARY = set(".:!?·—–-|(•;\n\"'“")


def digits(n: str) -> str:
    return re.sub(r"\D", "", n)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+", text) if s.strip()]


# --------------------------------------------------------------------------- validador


class CVValidator:
    """Se construye una vez por CV maestro; valida textos sueltos y CV adaptados completos."""

    def __init__(
        self,
        cv: MasterCV,
        facts: Mapping[str, Any],
        aliases: TechAliases,
        limits: Limits | None = None,
        *,
        job_company: str = "",
        job_text: str = "",
        offer_terms: Iterable[str] = (),
    ) -> None:
        self.cv = cv
        self.aliases = aliases
        self.limits = limits or Limits()
        self.job_company = job_company.strip()
        techs = dict(facts.get("technologies") or {})
        self.all_tech = {aliases.normalize(t) for t in techs} | {
            aliases.normalize(t) for t in cv.skill_names()
        }
        self.training = {
            aliases.normalize(t) for t, info in techs.items() if (info or {}).get("training_only")
        }
        # Corpus del CV maestro (palabras plegadas y claves normalizadas).
        strings = list(_walk_strings(cv.model_dump()))
        for t in self.all_tech:
            strings.append(t)
            strings.extend(aliases.aliases_for(t))
        self.corpus_folded = expand_glossary(fold("\n".join(strings)))
        self.corpus_words = set(re.findall(r"[a-z0-9]+", self.corpus_folded))
        self.corpus_keys = {norm_key(w) for s in strings for w in _TOKEN_RE.findall(s)}
        self.corpus_keys |= {norm_key(s) for s in strings}
        self.whitelist = _BASE_WHITELIST | {fold(m) for m in _MONTHS}
        # Nombres propios de la oferta (en mayúscula a mitad de frase y nunca en minúscula):
        # copiarlos al CV sería inventar.
        caps = {
            fold(m.group(0)) for m in _CAP_WORD_RE.finditer(job_text)
            if (prev := job_text[: m.start()].rstrip()) and prev[-1] not in _SENTENCE_BOUNDARY
        }  # fmt: skip
        lower = set(re.findall(r"\b[a-záéíóúñüç]{3,}\b", job_text))
        self.job_proper = caps - {fold(w) for w in lower} - self.corpus_words
        self.job_folded = fold(job_text)
        # Requisitos de la oferta que NO tienes: si aparecen en un texto generado, es invención.
        self.offer_terms = sorted({
            ft for t in offer_terms if (ft := " ".join(fold(t).split()))
            and len(ft) > 2 and not _in_folded(ft, self.corpus_folded)
        })  # fmt: skip
        if self.job_company:
            self.job_proper -= set(re.findall(r"[a-z0-9]+", fold(self.job_company)))
        # Números permitidos en el resumen: cualquiera del maestro + años de las fechas.
        nums = {digits(n) for _, _, t in cv.iter_texts() for n in extract_numbers(t)}
        for x in [*cv.education, *cv.experience, *cv.projects]:
            for d in (x.start, x.end):
                if d and d[:4].isdigit():
                    nums.add(d[:4])
        self.summary_numbers = frozenset(n for n in nums if n)
        self.tech_months = _technical_months(cv)
        # El resumen puede citar cualquier tecnología que aparezca en los textos del maestro.
        for _, _, t in cv.iter_texts():
            self.all_tech |= self.detect_tech(t)
        self._bullets = {b.id: b for _, _, b in cv.iter_bullets()}

    # ------------------------------------------------------------------ ámbitos

    def detect_tech(self, text: str) -> set[str]:
        from jobhunter.pipeline.match import detect_technologies

        found = set(detect_technologies(self.aliases, text))
        # Las palabras de una tecnología compuesta no cuentan sueltas ("REST" en "Django REST
        # Framework").
        rest = text
        for t in found:
            for form in sorted([t, *self.aliases.aliases_for(t)], key=len, reverse=True):
                if " " in form:
                    rest = re.sub(re.escape(form), " ", rest, flags=re.I)
        for tok in _TOKEN_RE.findall(rest):
            known = len(tok) > 1 and self.aliases.is_known(tok)
            if known and (_looks_technical(tok) or tok[:1].isupper()):
                found.add(self.aliases.normalize(tok))
        return found

    def scope(
        self, kind: str, original: str, extra_tech: Iterable[str] = (), *, translated: bool = False
    ) -> Scope:
        if kind == "summary":
            tech = set(self.all_tech)
            nums = set(self.summary_numbers)
        else:
            tech = self.detect_tech(original) | {self.aliases.normalize(t) for t in extra_tech}
            nums = set()
        nums |= {digits(n) for n in extract_numbers(original)}
        return Scope(kind, original, frozenset(tech), frozenset(n for n in nums if n), translated)

    def bullet_scope(self, bullet_id: str, *, translated: bool = False) -> Scope:
        b = self._bullets[bullet_id]
        return self.scope("bullet", b.text, b.tech, translated=translated)

    # ------------------------------------------------------------------ texto

    def check_text(self, text: str, scope: Scope, path: str = "") -> list[Violation]:
        out: list[Violation] = []

        def add(rule: str, reason: str, sev: Severity = "error") -> None:
            out.append(Violation(rule, path or scope.kind, text, reason, sev))

        if not text.strip():
            add("length", "texto vacío")
            return out
        # placeholders
        for m in _PLACEHOLDER_RE.finditer(text):
            if m.group(0) not in scope.original:
                add("placeholder", f"marcador sin resolver «{m.group(0)}»")
        # longitud
        n, n0 = len(text), len(scope.original)
        if scope.kind == "summary":
            if n > self.limits.summary_max_chars:
                add("length", f"resumen de {n} caracteres (máx. {self.limits.summary_max_chars})")
        else:
            cap = max(int(n0 * 1.6), n0 + 40)
            if scope.kind == "bullet":
                cap = min(cap, max(self.limits.bullet_max_chars, n0))
            if n > cap:
                add("length", f"{n} caracteres (máx. {cap} para este elemento)")
        folded = fold(text)
        orig_folded = fold(scope.original)
        # cifras
        for num in extract_numbers(text):
            d = digits(num)
            if d and d not in scope.allowed_numbers:
                add("number", f"la cifra «{num}» no está en el original")
        for word, value in _NUMBER_WORDS.items():
            new = re.search(rf"\b{word}\b", folded) and not re.search(rf"\b{word}\b", orig_folded)
            if new and str(value) not in scope.allowed_numbers:
                add("number", f"la cantidad «{word}» no está en el original")
        for q in _QUANTIFIERS:
            if re.search(rf"\b{q}\b", folded) and not re.search(rf"\b{q}\b", orig_folded):
                add("number", f"la cantidad «{q}» no está en el original")
        # años de experiencia
        for m in _YEARS_RE.finditer(folded):
            raw = m.group(1) or m.group(2) or ""
            claimed = _years_value(raw)
            if claimed is not None and claimed * 12 > self.tech_months + 3:
                have = self.tech_months / 12
                add("years_claim", f"declara {raw} año(s) de experiencia; las fechas de tu "
                                   f"experiencia técnica suman {have:.1f}")  # fmt: skip
        # tecnologías
        for t in sorted(self.detect_tech(text)):
            if t not in scope.allowed_tech:
                where = "el CV maestro" if scope.kind == "summary" else "el original"
                add("tech", f"la tecnología «{t}» no está en {where}")
            elif t in self.training and scope.kind == "summary":
                sent = next((s for s in _sentences(text) if t.lower() in s.lower()), text)
                if _TRAINING_WORDS.search(fold(sent)):
                    pass  # presentada como formación
                elif _EXPERIENCE_WORDS.search(fold(sent)):
                    add("tech", f"«{t}» es solo de formación y se presenta como experiencia")
                else:
                    add("tech", f"«{t}» es solo de formación: preséntala como tal", "warning")
        # términos técnicos desconocidos
        for tok in _TOKEN_RE.findall(text):
            tok = tok.rstrip(".-/")
            if not _looks_technical(tok) or self.aliases.is_known(tok):
                continue
            if norm_key(tok) in self.corpus_keys or fold(tok) in self.whitelist:
                continue
            if any(norm_key(tok) == norm_key(p) for p in re.findall(r"\S+", scope.original)):
                continue
            add("unknown_term", f"«{tok}» no aparece en el CV maestro")
        # nombres propios
        for m in _CAP_WORD_RE.finditer(text):
            w = fold(m.group(0))
            if w in self.corpus_words or w in self.whitelist or w in orig_folded.split():
                continue
            if self.aliases.is_known(m.group(0)):
                continue  # ya lo cubre la regla de tecnologías
            prev = text[: m.start()].rstrip()
            at_start = not prev or prev[-1] in _SENTENCE_BOUNDARY
            if w in self.job_proper:
                add("proper_noun", f"«{m.group(0)}» viene de la oferta, no de tu CV")
            elif not at_start and scope.kind not in ("label", "category", "lang"):
                # En el mismo idioma, una mayúscula a mitad de frase es un nombre propio nuevo
                # (producto, empresa…). En una traducción puede ser un título en inglés: aviso.
                sev: Severity = "warning" if scope.translated else "error"
                add("proper_noun", f"«{m.group(0)}» no aparece en el CV maestro", sev)
        # expresiones copiadas de la oferta sin respaldo en el original
        ref = self.corpus_folded if scope.kind == "summary" else expand_glossary(orig_folded)
        for phrase in offer_phrases(folded, self.job_folded, ref):
            add("offer_phrase", f"«{phrase}» viene de la oferta y no tiene respaldo en el original")
        # reformulación en el mismo idioma: palabras de contenido nuevas = hechos nuevos
        if not scope.translated and scope.kind in ("bullet", "summary", "description"):
            novel = novel_words(folded, ref)
            if len(novel) >= 2:
                add("novel_words", "añade contenido que no está en el original: "
                                   + ", ".join(novel[:6]))  # fmt: skip
        # requisitos de la oferta que no tienes
        for term in self.offer_terms:
            if _in_folded(term, folded) and not _in_folded(term, expand_glossary(orig_folded)):
                add("offer_term", f"«{term}» lo pide la oferta, pero no está en tu CV maestro")
        # cargos / responsabilidades infladas
        for pat in _ROLE_TERMS:
            m = re.search(pat + r"[a-z]*", folded)
            if m and not re.search(pat, self.corpus_folded):
                add("role_inflation", f"«{m.group(0)}» no está en el CV maestro (cargo o "
                                      "responsabilidad no respaldada)")  # fmt: skip
        return _dedupe(out)

    # ------------------------------------------------------------------ CV completo

    def check_tailored(self, tcv: TailoredCV) -> ValidationReport:
        rep = ValidationReport()
        rep.violations.extend(self._check_entities(tcv))
        for path, kind, t in tcv.iter_texts():
            if kind == "bullet" and t.key not in self._bullets:
                continue  # ya reportado en entities
            rep.violations.extend(self.check_text(t.text, self._text_scope(tcv, kind, t), path))
        return rep

    def _text_scope(self, tcv: TailoredCV, kind: str, t: TText) -> Scope:
        translated = tcv.lang != tcv.source_lang
        if kind == "bullet":
            return self.bullet_scope(t.key, translated=translated)
        if kind == "description":
            pid = t.key.removeprefix("desc:")
            proj = next((p for p in self.cv.projects if p.id == pid), None)
            return self.scope(kind, t.original, proj.tech if proj else (), translated=translated)
        return self.scope(kind, t.original, translated=translated)

    def check_edit(self, tcv: TailoredCV, path: str, text: str) -> list[Violation]:
        """Revalida un texto editado a mano (la ruta es la de `TailoredCV.iter_texts`)."""
        for p, kind, t in tcv.iter_texts():
            if p == path:
                if kind == "bullet" and t.key not in self._bullets:
                    return []
                return self.check_text(text, self._text_scope(tcv, kind, t), path)
        raise KeyError(path)

    def check_pages(self, pages: int, rep: ValidationReport) -> None:
        if pages > self.limits.max_pages:
            rep.violations.append(Violation(
                "length", "pdf", f"{pages} páginas",
                f"el PDF tiene {pages} páginas (máx. {self.limits.max_pages})", "warning",
            ))  # fmt: skip

    def _check_entities(self, tcv: TailoredCV) -> list[Violation]:
        out: list[Violation] = []
        cv = self.cv

        def bad(path: str, what: str, value: str) -> None:
            out.append(Violation("entity", path, value, f"{what} distinto del CV maestro"))

        b = cv.basics
        for name in ("name", "email", "phone", "location"):
            if getattr(tcv.basics, name) != getattr(b, name):
                bad(f"basics.{name}", name, getattr(tcv.basics, name))
        links = {k: v for k, v in b.links.model_dump().items() if v}
        if tcv.basics.links != links:
            bad("basics.links", "enlaces", str(tcv.basics.links))
        _check_originals(out, "basics.label", [tcv.basics.label] if tcv.basics.label else [],
                         [b.label] if b.label else [])  # fmt: skip
        _check_originals(out, "basics.extras", tcv.basics.extras, list(b.extras))
        if tcv.summary is not None:
            variants = {s.id: s.text for s in cv.summary_variants}
            if tcv.summary_source_id not in variants:
                bad("summary", "variante de resumen", str(tcv.summary_source_id))
            elif tcv.summary.original != variants[tcv.summary_source_id]:
                bad("summary", "texto original del resumen", tcv.summary.original)

        exps = {x.id: x for x in cv.experience}
        for x in tcv.experience:
            m = exps.get(x.id)
            if m is None:
                bad(f"experience[{x.id}]", "experiencia inexistente", x.id)
                continue
            for f in ("company", "role", "location", "start", "end"):
                if getattr(x, f) != getattr(m, f):
                    bad(f"experience[{x.id}].{f}", _FIELD_ES[f], getattr(x, f))
            _check_originals(out, f"experience[{x.id}].role",
                             [x.role_text] if x.role_text else [], [m.role])  # fmt: skip
            if [(p.start, p.end) for p in x.periods] != [(p.start, p.end) for p in m.periods]:
                bad(f"experience[{x.id}].periods", "periodos", str(x.periods))
            _check_bullets(out, f"experience[{x.id}]", x.bullets, {bl.id: bl.text for bl in
                                                                  m.bullets})  # fmt: skip
        projs = {p.id: p for p in cv.projects}
        for p in tcv.projects:
            m = projs.get(p.id)
            if m is None:
                bad(f"projects[{p.id}]", "proyecto inexistente", p.id)
                continue
            for f in ("name", "url", "start", "end"):
                if getattr(p, f) != getattr(m, f):
                    bad(f"projects[{p.id}].{f}", _FIELD_ES[f], getattr(p, f))
            if p.tech != list(m.tech):
                bad(f"projects[{p.id}].tech", "tecnologías del proyecto", ", ".join(p.tech))
            if p.description is not None and p.description.original != m.description:
                bad(f"projects[{p.id}].description", "descripción original", p.description.original)
            _check_bullets(out, f"projects[{p.id}]", p.bullets, {bl.id: bl.text for bl in
                                                                m.bullets})  # fmt: skip
        edus = {e.id: e for e in cv.education}
        for e in tcv.education:
            m = edus.get(e.id)
            if m is None:
                bad(f"education[{e.id}]", "formación inexistente", e.id)
                continue
            for f in ("institution", "degree", "area", "location", "start", "end"):
                if getattr(e, f) != getattr(m, f):
                    bad(f"education[{e.id}].{f}", _FIELD_ES[f], getattr(e, f))
            _check_originals(out, f"education[{e.id}].details", e.details, list(m.details))
        groups = {g.id: g for g in cv.skills}
        for g in tcv.skills:
            m = groups.get(g.id)
            if m is None:
                bad(f"skills[{g.id}]", "grupo de skills inexistente", g.id)
                continue
            if g.category.original != m.category:
                bad(f"skills[{g.id}].category", "categoría original", g.category.original)
            known = {i.name: i.is_training for i in m.items}
            for item in g.items:
                if item.name not in known:
                    bad(f"skills[{g.id}]", "skill que no está en el grupo", item.name)
                elif item.training != known[item.name]:
                    bad(f"skills[{g.id}].{item.name}", "nivel (formación)", item.name)
        langs = [(la.lang, la.level) for la in cv.languages]
        if [(la.lang.original, la.level.original) for la in tcv.languages] != langs[
            : len(tcv.languages)
        ]:
            bad("languages", "idiomas", str([la.lang.text for la in tcv.languages]))
        certs = {c.id: c for c in cv.certifications}
        for c in tcv.certifications:
            m = certs.get(c.id)
            if m is None or (c.name, c.issuer, c.date) != (m.name, m.issuer, m.date):
                bad(f"certifications[{c.id}]", "certificación", c.name)
        return out


_FIELD_ES = {
    "company": "empresa", "role": "cargo", "location": "ubicación", "start": "fecha de inicio",
    "end": "fecha de fin", "name": "nombre", "url": "URL", "institution": "centro",
    "degree": "titulación", "area": "área",
}  # fmt: skip


def _check_bullets(
    out: list[Violation], path: str, bullets: list[TText], master: Mapping[str, str]
) -> None:
    for bl in bullets:
        if bl.key not in master:
            out.append(Violation("entity", f"{path}.bullets", bl.text,
                                 f"bullet «{bl.key}» inexistente en esta entrada"))  # fmt: skip
        elif bl.original != master[bl.key]:
            out.append(Violation("entity", f"{path}.bullets[{bl.key}]", bl.original,
                                 "texto original del bullet distinto del CV maestro"))  # fmt: skip


def _check_originals(
    out: list[Violation], path: str, items: list[TText], master: list[str]
) -> None:
    for t in items:
        if t.original not in master:
            out.append(Violation("entity", path, t.original, "texto original distinto del maestro"))


def _walk_strings(node: Any) -> Iterable[str]:
    if isinstance(node, str):
        if node:
            yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k not in ("id", "tags"):
                yield from _walk_strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_strings(v)


# Conceptos frecuentes ES ↔ EN (texto plegado). Si el maestro dice "pruebas", una traducción
# que diga "testing" no inventa nada. Solo equivalencias exactas, nada de "parecidos".
GLOSSARY: tuple[tuple[str, ...], ...] = (
    ("pruebas", "testing", "tests", "test"),
    ("bases de datos", "base de datos", "databases", "database"),
    ("depuracion", "debugging"),
    ("optimizacion", "optimization", "optimisation"),
    ("automatizacion", "automation"),
    ("desarrollo", "development"),
    ("despliegue", "deployment"),
    ("control de versiones", "version control"),
    ("metodologias agiles", "agile methodologies", "agil", "agile"),
    ("trabajo en equipo", "teamwork"),
    ("aplicaciones moviles", "app movil", "mobile applications", "mobile apps", "mobile app"),
    ("aplicaciones multiplataforma", "multiplatform applications", "cross-platform applications"),
    ("herramientas internas", "internal tools"),
    ("scripts", "scripting"),
    ("desarrollo web", "web development"),
    ("logistica", "logistics"),
    ("traduccion", "translation", "localization"),
)


_STOP = frozenset([
    "with", "from", "that", "this", "your", "their", "they", "them", "have", "will", "when",
    "where", "which", "while", "into", "onto", "about", "using", "used", "also", "more", "most",
    "such", "than", "then", "there", "these", "those", "were", "been", "being", "over", "para",
    "como", "esta", "este", "estos", "estas", "sobre", "entre", "desde", "hasta", "donde",
    "cuando", "tambien", "mediante", "segun", "todo", "toda", "todos", "todas", "muy", "mas",
    "cada", "otro", "otra", "otros", "otras",
])  # fmt: skip


def _content_words(folded: str) -> list[str]:
    return re.findall(r"[a-z][a-z0-9+#]{3,}", folded)


def _present(word: str, ref_words: set[str], ref_prefixes: set[str]) -> bool:
    """La palabra (o un cognado: mismos 5 primeros caracteres) aparece en la referencia."""
    return word in ref_words or (len(word) >= 5 and word[:5] in ref_prefixes)


# Conectores habituales al reformular (no aportan hechos).
_GLUE = frozenset({
    "mediante", "usando", "utilizando", "aplicando", "empleando", "junto", "dentro", "durante",
    "using", "through", "within", "during", "across", "based", "along", "including", "incluyendo",
})  # fmt: skip


def novel_words(folded: str, ref_folded: str) -> list[str]:
    """Palabras de contenido del texto que no están en la referencia (ni como cognado)."""
    ref_words = set(_content_words(ref_folded))
    ref_prefixes = {w[:5] for w in ref_words if len(w) >= 5}
    out: list[str] = []
    for w in _content_words(folded):
        if w in _STOP or w in _GLUE or w in out or _present(w, ref_words, ref_prefixes):
            continue
        out.append(w)
    return out


def offer_phrases(folded: str, job_folded: str, ref_folded: str) -> list[str]:
    """Pares de palabras del texto generado que están en la oferta y sin respaldo en `ref`.

    Detecta relleno copiado de la oferta ("clean code", "programming fundamentals") que no son
    tecnologías ni cargos. Basta con que una de las dos palabras tenga respaldo para no marcar
    (así una traducción fiel no da falsos positivos).
    """
    if not job_folded:
        return []
    ref_words = set(_content_words(ref_folded))
    ref_prefixes = {w[:5] for w in ref_words if len(w) >= 5}
    words = [w for w in _content_words(folded)]
    out = []
    for a, b in zip(words, words[1:], strict=False):
        if a in _STOP or b in _STOP:
            continue
        if _present(a, ref_words, ref_prefixes) or _present(b, ref_words, ref_prefixes):
            continue
        phrase = f"{a} {b}"
        if _in_folded(phrase, folded) and _in_folded(phrase, job_folded) and phrase not in out:
            out.append(phrase)
    return out


def expand_glossary(folded: str) -> str:
    """Añade al texto plegado las equivalencias de los conceptos que contiene."""
    extra = [t for group in GLOSSARY if any(_in_folded(g, folded) for g in group) for t in group]
    return folded + ("\n" + "\n".join(extra) if extra else "")


def _in_folded(term: str, folded: str) -> bool:
    """¿Aparece `term` (ya plegado) como palabra/frase completa en `folded`?"""
    pat = r"[\s\-]+".join(re.escape(w) for w in re.split(r"[\s\-]+", term) if w)
    return bool(pat) and re.search(rf"(?<![a-z0-9]){pat}(?![a-z0-9])", folded) is not None


def _looks_technical(tok: str) -> bool:
    if len(tok) < 2 or not re.search(r"[A-Za-z]", tok):
        return False
    if re.search(r"[+#]", tok) or re.search(r"[A-Za-z]\.[A-Za-z]", tok):
        return True
    if re.search(r"[A-Za-z]\d|\d[A-Za-z]", tok):
        return True
    if tok.isupper() and tok.isalpha():
        return True
    return bool(re.search(r"[a-z][A-Z]", tok))  # CamelCase / mayúscula interna


def _years_value(raw: str) -> float | None:
    raw = raw.strip()
    if raw in ("un", "una", "one", "a", "an"):
        return 1
    if raw in _NUMBER_WORDS:
        return _NUMBER_WORDS[raw]
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return None


def _months_between(start: str, end: str) -> int:
    from datetime import date

    s = date_key(start)
    if s is None:
        return 0
    if end == "present" or not end:
        t = date.today()
        e = (t.year, t.month, t.day)
    else:
        e = date_key(end, end=True) or s
    return max(0, (e[0] - s[0]) * 12 + (e[1] - s[1]) + 1)


def _technical_months(cv: MasterCV) -> int:
    total = 0
    for x in cv.experience:
        if not is_technical(x):
            continue
        spans = [(p.start, p.end) for p in x.periods] or [(x.start, x.end)]
        total += sum(_months_between(s, e) for s, e in spans)
    return total


def _dedupe(vs: list[Violation]) -> list[Violation]:
    seen: set[tuple[str, str, str]] = set()
    out = []
    for v in vs:
        k = (v.rule, v.path, v.reason)
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def feedback_text(violations: Iterable[Violation]) -> str:
    """Lista de problemas para reenviar al LLM como feedback."""
    return "\n".join(v.feedback() for v in violations if v.severity == "error")
