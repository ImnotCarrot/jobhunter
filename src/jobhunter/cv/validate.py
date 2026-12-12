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
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from jobhunter.cv import rules
from jobhunter.cv.aliases import TechAliases, norm_key
from jobhunter.cv.facts import extract_numbers
from jobhunter.cv.rules import Issue, Severity, digits
from jobhunter.cv.schema import MasterCV, date_key, is_technical
from jobhunter.cv.tailored import TailoredCV, TText
from jobhunter.text import fold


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


@dataclass(frozen=True)
class _Text:
    """Un texto a validar, ya preparado para las reglas."""

    text: str
    folded: str
    orig_folded: str
    ref: str  # con qué se comparan las palabras nuevas (el original o, en el resumen, el CV)
    scope: Scope


# --------------------------------------------------------------------------- patrones

# Términos con pinta técnica: CamelCase, mayúscula interna, sigla, letras+dígitos, + # o .js
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#.\-/]*[A-Za-z0-9+#]|[A-Za-z]")
_CAP_WORD_RE = re.compile(r"\b[A-ZÁÉÍÓÚÑÜ][a-záéíóúñüç]{2,}\b")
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
        """Aplica al texto todas las reglas `_rule_*` y devuelve lo que no pasa."""
        if not text.strip():
            return [Violation("length", path or scope.kind, text, "texto vacío")]
        orig_folded = fold(scope.original)
        ref = self.corpus_folded if scope.kind == "summary" else expand_glossary(orig_folded)
        t = _Text(text, fold(text), orig_folded, ref, scope)
        checks = (
            self._rule_placeholder, self._rule_length, self._rule_numbers, self._rule_years,
            self._rule_tech, self._rule_unknown_terms, self._rule_proper_nouns,
            self._rule_offer_phrases, self._rule_novel_words, self._rule_offer_terms,
            self._rule_role_inflation,
        )  # fmt: skip
        found = [
            Violation(rule, path or scope.kind, text, reason, sev)
            for check in checks
            for rule, reason, sev in check(t)
        ]
        return _dedupe(found)

    # ------------------------------------------------------------------ reglas de un texto

    def _rule_placeholder(self, t: _Text) -> list[Issue]:
        return rules.placeholders(t.text, t.scope.original)

    def _rule_length(self, t: _Text) -> list[Issue]:
        n, n0 = len(t.text), len(t.scope.original)
        if t.scope.kind == "summary":
            cap = self.limits.summary_max_chars
            if n > cap:
                return [("length", f"resumen de {n} caracteres (máx. {cap})", "error")]
            return []
        cap = max(int(n0 * 1.6), n0 + 40)  # una reformulación puede crecer, pero poco
        if t.scope.kind == "bullet":
            cap = min(cap, max(self.limits.bullet_max_chars, n0))
        if n > cap:
            return [("length", f"{n} caracteres (máx. {cap} para este elemento)", "error")]
        return []

    def _rule_numbers(self, t: _Text) -> list[Issue]:
        return rules.numbers(t.text, t.folded, t.scope.allowed_numbers, t.orig_folded,
                             "el original")  # fmt: skip

    def _rule_years(self, t: _Text) -> list[Issue]:
        return rules.years_claim(t.folded, self.tech_months)

    def _rule_tech(self, t: _Text) -> list[Issue]:
        """Tecnologías que el elemento no tiene, o de formación presentadas como experiencia."""
        out: list[Issue] = []
        for tech in sorted(self.detect_tech(t.text)):
            if tech not in t.scope.allowed_tech:
                where = "el CV maestro" if t.scope.kind == "summary" else "el original"
                out.append(("tech", f"la tecnología «{tech}» no está en {where}", "error"))
            elif tech in self.training and t.scope.kind == "summary":
                sent = next((s for s in _sentences(t.text) if tech.lower() in s.lower()), t.text)
                if _TRAINING_WORDS.search(fold(sent)):
                    continue  # presentada como formación
                if _EXPERIENCE_WORDS.search(fold(sent)):
                    out.append(("tech", f"«{tech}» es solo de formación y se presenta como "
                                        "experiencia", "error"))  # fmt: skip
                else:
                    out.append(("tech", f"«{tech}» es solo de formación: preséntala como tal",
                                "warning"))  # fmt: skip
        return out

    def _rule_unknown_terms(self, t: _Text) -> list[Issue]:
        """Palabras con pinta técnica (K8s, GraphQL) que no salen en el CV maestro."""
        original_keys = {norm_key(p) for p in re.findall(r"\S+", t.scope.original)}
        out: list[Issue] = []
        for tok in _TOKEN_RE.findall(t.text):
            tok = tok.rstrip(".-/")
            if not _looks_technical(tok) or self.aliases.is_known(tok):
                continue
            if norm_key(tok) in self.corpus_keys or fold(tok) in self.whitelist:
                continue
            if norm_key(tok) in original_keys:
                continue
            out.append(("unknown_term", f"«{tok}» no aparece en el CV maestro", "error"))
        return out

    def _rule_proper_nouns(self, t: _Text) -> list[Issue]:
        """Nombres propios (en mayúscula a mitad de frase) que no están en el CV."""
        out: list[Issue] = []
        for m in _CAP_WORD_RE.finditer(t.text):
            w = fold(m.group(0))
            if w in self.corpus_words or w in self.whitelist or w in t.orig_folded.split():
                continue
            if self.aliases.is_known(m.group(0)):
                continue  # ya lo cubre la regla de tecnologías
            prev = t.text[: m.start()].rstrip()
            at_start = not prev or prev[-1] in _SENTENCE_BOUNDARY
            if w in self.job_proper:
                out.append(("proper_noun", f"«{m.group(0)}» viene de la oferta, no de tu CV",
                            "error"))  # fmt: skip
            elif not at_start and t.scope.kind not in ("label", "category", "lang"):
                # En el mismo idioma es un nombre propio nuevo (producto, empresa…). En una
                # traducción puede ser un título en inglés: solo aviso.
                sev: Severity = "warning" if t.scope.translated else "error"
                out.append(("proper_noun", f"«{m.group(0)}» no aparece en el CV maestro", sev))
        return out

    def _rule_offer_phrases(self, t: _Text) -> list[Issue]:
        """Expresiones copiadas de la oferta sin respaldo («clean code»)."""
        return [
            ("offer_phrase", f"«{p}» viene de la oferta y no tiene respaldo en el original",
             "error")
            for p in offer_phrases(t.folded, self.job_folded, t.ref)
        ]  # fmt: skip

    def _rule_novel_words(self, t: _Text) -> list[Issue]:
        """Al reformular en el mismo idioma, palabras de contenido nuevas = hechos nuevos."""
        if t.scope.translated or t.scope.kind not in ("bullet", "summary", "description"):
            return []
        novel = novel_words(t.folded, t.ref)
        if len(novel) < 2:
            return []
        return [("novel_words", "añade contenido que no está en el original: "
                 + ", ".join(novel[:6]), "error")]  # fmt: skip

    def _rule_offer_terms(self, t: _Text) -> list[Issue]:
        """Requisitos de la oferta que no tienes y aparecen en el texto."""
        orig = expand_glossary(t.orig_folded)
        return [
            ("offer_term", f"«{term}» lo pide la oferta, pero no está en tu CV maestro", "error")
            for term in self.offer_terms
            if _in_folded(term, t.folded) and not _in_folded(term, orig)
        ]

    def _rule_role_inflation(self, t: _Text) -> list[Issue]:
        """Cargos o niveles («senior», «experto») que no están en el CV maestro."""
        out: list[Issue] = []
        for pat in _ROLE_TERMS:
            m = re.search(pat + r"[a-z]*", t.folded)
            if m and not re.search(pat, self.corpus_folded):
                out.append(("role_inflation", f"«{m.group(0)}» no está en el CV maestro (cargo "
                            "o responsabilidad no respaldada)", "error"))  # fmt: skip
        return out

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
        """Empresa, cargo, fechas, centro, enlaces…: deben ser idénticos al CV maestro por id."""
        out: list[Violation] = []
        for check in (
            self._entities_basics, self._entities_summary, self._entities_experience,
            self._entities_projects, self._entities_education, self._entities_skills,
            self._entities_languages, self._entities_certifications,
        ):  # fmt: skip
            check(tcv, out)
        return out

    def _entities_basics(self, tcv: TailoredCV, out: list[Violation]) -> None:
        b = self.cv.basics
        for name in ("name", "email", "phone", "location"):
            if getattr(tcv.basics, name) != getattr(b, name):
                out.append(_differs(f"basics.{name}", name, getattr(tcv.basics, name)))
        links = {k: v for k, v in b.links.model_dump().items() if v}
        if tcv.basics.links != links:
            out.append(_differs("basics.links", "enlaces", str(tcv.basics.links)))
        label = [tcv.basics.label] if tcv.basics.label else []
        _check_originals(out, "basics.label", label, [b.label] if b.label else [])
        _check_originals(out, "basics.extras", tcv.basics.extras, list(b.extras))

    def _entities_summary(self, tcv: TailoredCV, out: list[Violation]) -> None:
        if tcv.summary is None:
            return
        variants = {s.id: s.text for s in self.cv.summary_variants}
        if tcv.summary_source_id not in variants:
            out.append(_differs("summary", "variante de resumen", str(tcv.summary_source_id)))
        elif tcv.summary.original != variants[tcv.summary_source_id]:
            out.append(_differs("summary", "texto original del resumen", tcv.summary.original))

    def _entities_experience(self, tcv: TailoredCV, out: list[Violation]) -> None:
        master = {x.id: x for x in self.cv.experience}
        for x in tcv.experience:
            path = f"experience[{x.id}]"
            m = master.get(x.id)
            if m is None:
                out.append(_differs(path, "experiencia inexistente", x.id))
                continue
            _check_fields(out, path, x, m, ("company", "role", "location", "start", "end"))
            _check_originals(out, f"{path}.role", [x.role_text] if x.role_text else [], [m.role])
            if [(p.start, p.end) for p in x.periods] != [(p.start, p.end) for p in m.periods]:
                out.append(_differs(f"{path}.periods", "periodos", str(x.periods)))
            _check_bullets(out, path, x.bullets, {bl.id: bl.text for bl in m.bullets})

    def _entities_projects(self, tcv: TailoredCV, out: list[Violation]) -> None:
        master = {p.id: p for p in self.cv.projects}
        for p in tcv.projects:
            path = f"projects[{p.id}]"
            m = master.get(p.id)
            if m is None:
                out.append(_differs(path, "proyecto inexistente", p.id))
                continue
            _check_fields(out, path, p, m, ("name", "url", "start", "end"))
            if p.tech != list(m.tech):
                out.append(_differs(f"{path}.tech", "tecnologías del proyecto", ", ".join(p.tech)))
            if p.description is not None and p.description.original != m.description:
                out.append(_differs(f"{path}.description", "descripción original",
                                    p.description.original))  # fmt: skip
            _check_bullets(out, path, p.bullets, {bl.id: bl.text for bl in m.bullets})

    def _entities_education(self, tcv: TailoredCV, out: list[Violation]) -> None:
        master = {e.id: e for e in self.cv.education}
        for e in tcv.education:
            path = f"education[{e.id}]"
            m = master.get(e.id)
            if m is None:
                out.append(_differs(path, "formación inexistente", e.id))
                continue
            fields = ("institution", "degree", "area", "location", "start", "end")
            _check_fields(out, path, e, m, fields)
            _check_originals(out, f"{path}.details", e.details, list(m.details))

    def _entities_skills(self, tcv: TailoredCV, out: list[Violation]) -> None:
        master = {g.id: g for g in self.cv.skills}
        for g in tcv.skills:
            path = f"skills[{g.id}]"
            m = master.get(g.id)
            if m is None:
                out.append(_differs(path, "grupo de skills inexistente", g.id))
                continue
            if g.category.original != m.category:
                what, value = "categoría original", g.category.original
                out.append(_differs(f"{path}.category", what, value))
            known = {i.name: i.is_training for i in m.items}
            for item in g.items:
                if item.name not in known:
                    out.append(_differs(path, "skill que no está en el grupo", item.name))
                elif item.training != known[item.name]:
                    out.append(_differs(f"{path}.{item.name}", "nivel (formación)", item.name))

    def _entities_languages(self, tcv: TailoredCV, out: list[Violation]) -> None:
        master = [(la.lang, la.level) for la in self.cv.languages]
        shown = [(la.lang.original, la.level.original) for la in tcv.languages]
        if shown != master[: len(tcv.languages)]:
            names = str([la.lang.text for la in tcv.languages])
            out.append(_differs("languages", "idiomas", names))

    def _entities_certifications(self, tcv: TailoredCV, out: list[Violation]) -> None:
        master = {c.id: c for c in self.cv.certifications}
        for c in tcv.certifications:
            m = master.get(c.id)
            if m is None or (c.name, c.issuer, c.date) != (m.name, m.issuer, m.date):
                out.append(_differs(f"certifications[{c.id}]", "certificación", c.name))


def _differs(path: str, what: str, value: str) -> Violation:
    return Violation("entity", path, value, f"{what} distinto del CV maestro")


def _check_fields(
    out: list[Violation], path: str, item: Any, master: Any, fields: tuple[str, ...]
) -> None:
    """Campos que se copian tal cual del maestro (empresa, fechas, centro…)."""
    for f in fields:
        if getattr(item, f) != getattr(master, f):
            out.append(_differs(f"{path}.{f}", _FIELD_ES[f], getattr(item, f)))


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
