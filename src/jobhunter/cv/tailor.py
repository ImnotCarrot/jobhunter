"""Adaptación del CV maestro a una oferta (docs/CV_TAILORING.md).

1. Relevancia determinista de bullets, proyectos y skills frente a los requisitos de la oferta
   (`match_skill` de la Fase 4). Es el fallback de la selección y el criterio de recorte.
2. Selección con el LLM: SOLO ids (esquema con `Literal` de los ids reales).
3. Resumen adaptado a la oferta (y al idioma).
4. Bullets: `full` → reformulados; `light` → intactos salvo traducción si cambia el idioma.
   Textos auxiliares (titular, categorías, detalles, idiomas…) solo se traducen.
5. Cada texto generado se valida contra su original; si falla, hasta `max_retries` reintentos
   con las violaciones como feedback y, si sigue fallando, vuelve al original (con aviso).
6. Validación final del CV completo (la hace quien llama y bloquea la exportación).
El LLM se inyecta (`LLMClient`), así que todo se puede probar con `FakeLLMClient`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from jobhunter.cv.aliases import TechAliases, norm_key
from jobhunter.cv.schema import MasterCV
from jobhunter.cv.tailored import SECTIONS, Lang, Mode, TailoredCV, TText, base_from_master
from jobhunter.cv.validate import CVValidator, Scope, Violation, feedback_text
from jobhunter.llm.base import LLMClient
from jobhunter.llm.errors import LLMError
from jobhunter.log import get_logger
from jobhunter.pipeline.language import detect_language
from jobhunter.pipeline.match import MatchContext, match_skill
from jobhunter.pipeline.requirements import JobRequirements
from jobhunter.pipeline.tech import detect_technologies
from jobhunter.prompts import render_prompt
from jobhunter.text import fold

log = get_logger("cv.tailor")

TASK_SELECT = "cv_select"
TASK_SUMMARY = "cv_summary"
TASK_BULLETS = "cv_bullets"
LANG_NAMES = {"es": "español", "en": "inglés"}
WEIGHT_MUST, WEIGHT_NICE, WEIGHT_KEYWORD = 3.0, 1.5, 1.0


def prompt_versions() -> str:
    refs = []
    for task in (TASK_SELECT, TASK_SUMMARY, TASK_BULLETS):
        s = render_prompt(f"{task}.system", **_DUMMY[task])
        u = render_prompt(f"{task}.user", **_DUMMY_USER[task])
        refs.append(f"{task}@{s.version}+{u.version}")
    return ",".join(refs)


_DUMMY: dict[str, dict[str, Any]] = {
    TASK_SELECT: {},
    TASK_SUMMARY: {"language_name": "español", "max_chars": 400},
    TASK_BULLETS: {"mode": "rewrite", "language_name": "español"},
}
_DUMMY_USER: dict[str, dict[str, Any]] = {
    TASK_SELECT: {"job_context": "", "catalog": ""},
    TASK_SUMMARY: {"job_context": "", "facts_text": "", "summary": "", "feedback": "",
                   "missing": "", "instructions": ""},
    TASK_BULLETS: {"mode": "rewrite", "job_context": "", "items": [], "missing": "",
                   "instructions": ""},
}


# --------------------------------------------------------------------------- entradas


@dataclass(frozen=True)
class Candidate:
    """Lo que se sabe del candidato: CV maestro, hechos permitidos, alias y perfil de búsqueda."""

    cv: MasterCV
    facts: dict[str, Any]
    aliases: TechAliases
    ctx: MatchContext


@dataclass(frozen=True)
class JobInfo:
    id: int
    title: str
    company: str
    description: str = ""
    req: JobRequirements | None = None


@dataclass(frozen=True)
class TailorOptions:
    mode: Mode = "light"
    lang: Lang | None = None  # None = idioma de la oferta
    use_llm: bool = True
    max_retries: int = 2
    temperature_select: float | None = None  # None = temperature_extract del cliente
    temperature_write: float = 0.3
    use_cache: bool = True
    # Indicación libre del candidato («más corto», «destaca el proyecto final»…): orienta el enfoque
    # del resumen y de los bullets reformulados; no aporta hechos (el validador no cambia).
    instructions: str = ""


@dataclass
class TextOutcome:
    key: str
    kind: str
    status: str  # rewritten | translated | fallback | original
    attempts: int
    violations: list[dict[str, str]] = field(default_factory=list)


@dataclass
class TailorResult:
    cv: TailoredCV
    relevance: dict[str, float]
    required: dict[str, float]  # tecnologías pedidas (canónicas) -> peso
    selection_source: Literal["llm", "rules"]
    outcomes: list[TextOutcome] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    llm_calls: int = 0

    @property
    def fallbacks(self) -> list[TextOutcome]:
        return [o for o in self.outcomes if o.status == "fallback"]


# --------------------------------------------------------------------------- relevancia


def offer_lang(job: JobInfo) -> Lang:
    if job.req is not None and job.req.offer_language in ("es", "en"):
        return job.req.offer_language  # type: ignore[return-value]
    detected = detect_language(f"{job.title}\n{job.description}")
    return "en" if detected == "en" else "es"


def source_lang(cv: MasterCV) -> Lang:
    text = "\n".join(t for _, _, t in cv.iter_texts())
    return "en" if detect_language(text) == "en" else "es"


def required_tech(ctx: MatchContext, job: JobInfo) -> tuple[dict[str, float], list[str]]:
    """Tecnologías del CV que pide la oferta (canónica -> peso) y palabras clave sueltas."""
    weights: dict[str, float] = {}
    keywords: list[str] = []

    def add(reqs: list[str], w: float) -> None:
        for r in reqs:
            m = match_skill(ctx, r)
            if m.via:
                k = ctx.aliases.normalize(m.via)
                weights[k] = max(weights.get(k, 0.0), w)
            keywords.append(r)

    if job.req is not None:
        add(job.req.must_have_skills, WEIGHT_MUST)
        add(job.req.nice_to_have_skills, WEIGHT_NICE)
        add(job.req.ats_keywords, WEIGHT_KEYWORD)
    else:
        add(detect_technologies(ctx.aliases, f"{job.title}\n{job.description}"), 2.0)
    return weights, keywords


def missing_offer_terms(ctx: MatchContext, job: JobInfo) -> list[str]:
    """Requisitos de la oferta que el CV maestro no cubre (ni de formación ni parecidos)."""
    if job.req is None:
        return []
    reqs = [*job.req.must_have_skills, *job.req.nice_to_have_skills, *job.req.ats_keywords]
    return [r for r in reqs if match_skill(ctx, r).status == "missing"]


def _kw_hits(text: str, keywords: list[str]) -> int:
    f = fold(text)
    words = {w for k in keywords for w in re.findall(r"[a-z0-9+#]{4,}", fold(k))}
    return sum(1 for w in words if re.search(rf"(?<![a-z0-9]){re.escape(w)}", f))


def compute_relevance(
    cv: MasterCV, aliases: TechAliases, weights: dict[str, float], keywords: list[str]
) -> dict[str, float]:
    rel: dict[str, float] = {}

    def tech_score(techs: list[str], text: str) -> float:
        found = {aliases.normalize(t) for t in techs} | set(detect_technologies(aliases, text))
        return sum(weights.get(t, 0.0) for t in found)

    for x in cv.experience:
        for b in x.bullets:
            rel[b.id] = tech_score(b.tech, b.text) + 0.5 * _kw_hits(b.text, keywords)
        rel[x.id] = max((rel[b.id] for b in x.bullets), default=0.0)
    for p in cv.projects:
        for b in p.bullets:
            rel[b.id] = tech_score(b.tech, b.text) + 0.5 * _kw_hits(b.text, keywords)
        # Mismo criterio que la experiencia (el mejor elemento), para poder compararlas.
        rel[p.id] = max(
            tech_score(p.tech, f"{p.name} {p.description}"),
            *(rel[b.id] for b in p.bullets),
        )
    for g in cv.skills:
        rel[g.id] = sum(weights.get(aliases.normalize(i.name), 0.0) for i in g.items)
    return rel


# --------------------------------------------------------------------------- selección (LLM)


def selection_model(cv: MasterCV) -> type[BaseModel]:
    """Esquema con `Literal` de los ids reales: el LLM no puede devolver otra cosa."""
    fields: dict[str, Any] = {}
    sums = tuple(s.id for s in cv.summary_variants)
    bullets = tuple(b.id for _, _, b in cv.iter_bullets())
    projects = tuple(p.id for p in cv.projects)
    groups = tuple(g.id for g in cv.skills)
    if sums:
        fields["summary_variant_id"] = (Literal[sums], ...)  # type: ignore[valid-type]
    if bullets:
        fields["bullet_ids"] = (list[Literal[bullets]], Field(default_factory=list))  # type: ignore[valid-type]
    if projects:
        fields["project_ids"] = (list[Literal[projects]], Field(default_factory=list))  # type: ignore[valid-type]
    if groups:
        fields["skill_group_ids"] = (list[Literal[groups]], Field(default_factory=list))  # type: ignore[valid-type]
    fields["projects_before_experience"] = (bool, False)
    return create_model("CVSelection", __config__=ConfigDict(extra="forbid"), **fields)


def job_context(job: JobInfo, *, with_description: bool = False, max_chars: int = 1500) -> str:
    lines = [f"Puesto: {job.title}", f"Empresa: {job.company}"]
    r = job.req
    if r is not None:
        if r.must_have_skills:
            lines.append("Obligatorio: " + ", ".join(r.must_have_skills))
        if r.nice_to_have_skills:
            lines.append("Valorable: " + ", ".join(r.nice_to_have_skills))
        if r.key_responsibilities:
            lines.append("Tareas: " + "; ".join(r.key_responsibilities))
        if r.ats_keywords:
            lines.append("Palabras clave: " + ", ".join(r.ats_keywords))
    if with_description or r is None:
        desc = job.description.strip()
        if desc:
            lines.append("Descripción (extracto):\n" + desc[:max_chars])
    return "\n".join(lines)


def catalog_text(cv: MasterCV) -> str:
    out = ["Resúmenes:"]
    out += [f"- {s.id}: {s.text}" for s in cv.summary_variants]
    out.append("Bullets (entrada → id: texto):")
    for x in cv.experience:
        out += [f"- [{x.role} @ {x.company}] {b.id}: {b.text}" for b in x.bullets]
    for p in cv.projects:
        out += [f"- [proyecto {p.name}] {b.id}: {b.text}" for b in p.bullets]
    if cv.projects:
        out.append("Proyectos:")
        out += [f"- {p.id}: {p.name} — {p.description} ({', '.join(p.tech)})" for p in cv.projects]
    out.append("Grupos de competencias:")
    out += [f"- {g.id}: {g.category}: {', '.join(i.name for i in g.items)}" for g in cv.skills]
    return "\n".join(out)


def facts_text(cv: MasterCV, facts: dict[str, Any]) -> str:
    lines = []
    if cv.basics.label:
        lines.append(f"Titular: {cv.basics.label}")
    for e in cv.education:
        lines.append(f"Formación: {e.degree} ({e.institution}, {e.start}–{e.end})")
        lines += [f"  - {d}" for d in e.details]
    for x in cv.experience:
        lines.append(f"Experiencia: {x.role} en {x.company} ({x.start}–{x.end})")
        lines += [f"  - {b.text}" for b in x.bullets]
    for p in cv.projects:
        lines.append(f"Proyecto: {p.name}: {p.description} ({', '.join(p.tech)})")
    techs = facts.get("technologies") or {}
    used = [t for t, i in techs.items() if not (i or {}).get("training_only")]
    training = [t for t, i in techs.items() if (i or {}).get("training_only")]
    if used:
        lines.append("Tecnologías usadas: " + ", ".join(sorted(used, key=str.lower)))
    if training:
        lines.append("Tecnologías solo de formación: " + ", ".join(sorted(training, key=str.lower)))
    if cv.languages:
        lines.append("Idiomas: " + ", ".join(f"{la.lang} ({la.level})" for la in cv.languages))
    return "\n".join(lines)


def _ordered(ids: list[str], preferred: list[str], rel: dict[str, float]) -> list[str]:
    """Primero el orden del LLM (solo ids válidos), después por relevancia y orden original."""
    valid = [i for i in dict.fromkeys(preferred) if i in ids]
    rest = sorted((i for i in ids if i not in valid), key=lambda i: (-rel.get(i, 0.0),
                                                                    ids.index(i)))  # fmt: skip
    return valid + rest


def apply_selection(
    tcv: TailoredCV, rel: dict[str, float], required: dict[str, float], aliases: TechAliases,
    sel: dict[str, Any],
) -> None:  # fmt: skip
    """Ordena y marca el CV adaptado. `sel` = salida del LLM (o {} para solo reglas)."""
    bullet_pref = list(sel.get("bullet_ids") or [])
    for entry in [*tcv.experience, *tcv.projects]:
        entry.relevance = rel.get(entry.id, 0.0)
        for b in entry.bullets:
            b.relevance = rel.get(b.key, 0.0)
        by_id = {b.key: b for b in entry.bullets}
        order = _ordered(list(by_id), bullet_pref, rel)
        entry.bullets = [by_id[i] for i in order]
    projects = {p.id: p for p in tcv.projects}
    tcv.projects = [projects[i] for i in _ordered(list(projects), sel.get("project_ids") or [],
                                                  rel)]  # fmt: skip
    groups = {g.id: g for g in tcv.skills}
    tcv.skills = [groups[i] for i in _ordered(list(groups), sel.get("skill_group_ids") or [], rel)]
    for g in tcv.skills:
        for item in g.items:
            item.highlighted = aliases.normalize(item.name) in required
        g.items.sort(key=lambda i: not i.highlighted)  # estable: destacadas primero
    proj_first = sel.get("projects_before_experience")
    if proj_first is None:  # solo reglas
        best_proj = max((p.relevance for p in tcv.projects), default=0.0)
        best_exp = max((x.relevance for x in tcv.experience if x.technical), default=0.0)
        proj_first = best_proj > best_exp
    order = list(SECTIONS)
    if proj_first and tcv.projects:
        order.remove("projects")
        order.insert(order.index("experience"), "projects")
    tcv.section_order = order


# --------------------------------------------------------------------------- textos (LLM)


class _SummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


def _items_model(keys: list[str]) -> type[BaseModel]:
    item = create_model(
        "CVTextItem", __config__=ConfigDict(extra="forbid"),
        key=(Literal[tuple(keys)], ...), text=(str, ...),  # type: ignore[valid-type]
    )  # fmt: skip
    return create_model("CVTextItems", __config__=ConfigDict(extra="forbid"),
                        items=(list[item], ...))  # type: ignore[valid-type]  # fmt: skip


@dataclass
class _Pending:
    text: TText
    kind: str
    scope: Scope
    max_chars: int
    source: str = ""  # texto que se envía al LLM (por defecto, el original)
    last: list[Violation] = field(default_factory=list)


class Tailor:
    def __init__(
        self,
        cv: MasterCV,
        facts: dict[str, Any],
        aliases: TechAliases,
        ctx: MatchContext,
        validator: CVValidator,
        llm: LLMClient | None,
        opts: TailorOptions,
    ) -> None:
        self.cv, self.facts, self.aliases, self.ctx = cv, facts, aliases, ctx
        self.validator, self.llm, self.opts = validator, llm, opts
        self.calls = 0
        self.missing: list[str] = []
        self._outcomes: dict[str, TextOutcome] = {}
        self.notes: list[str] = []

    @property
    def outcomes(self) -> list[TextOutcome]:
        return list(self._outcomes.values())

    # ------------------------------------------------------------------ llamada

    def _structured(self, schema: type[BaseModel], system: str, user: str, task: str,
                    temperature: float | None) -> BaseModel:  # fmt: skip
        assert self.llm is not None
        self.calls += 1
        return self.llm.generate_structured(
            schema, system, user, task=task, temperature=temperature,
            use_cache=self.opts.use_cache,
        )  # fmt: skip

    # ------------------------------------------------------------------ selección

    def select(self, job: JobInfo) -> dict[str, Any] | None:
        if self.llm is None:
            return None
        schema = selection_model(self.cv)
        system = render_prompt(f"{TASK_SELECT}.system").text
        user = render_prompt(f"{TASK_SELECT}.user", job_context=job_context(job),
                             catalog=catalog_text(self.cv)).text  # fmt: skip
        try:
            out = self._structured(schema, system, user, TASK_SELECT, self.opts.temperature_select)
        except LLMError as exc:
            self.notes.append(f"Selección con el LLM no disponible ({type(exc).__name__}); "
                              "orden por reglas.")  # fmt: skip
            log.warning("cv select failed", error=type(exc).__name__)
            return None
        return out.model_dump()

    # ------------------------------------------------------------------ resumen

    def summary(self, tcv: TailoredCV, job: JobInfo) -> None:
        """Adapta el resumen en el idioma del CV maestro (así se puede medir lo que añade) y,
        si la oferta va en otro idioma, lo traduce después con fidelidad."""
        if tcv.summary is None:
            return
        translate = tcv.lang != tcv.source_lang
        max_chars = self.validator.limits.summary_max_chars
        if self.llm is None:
            if translate:
                self._outcome(tcv.summary, "summary", "fallback", 0, [], "sin LLM")
            return
        sc = self.validator.scope("summary", tcv.summary.original)
        feedback = ""
        last: list[Violation] = []
        adapted = False
        attempt = 0
        for attempt in range(1, self.opts.max_retries + 2):  # noqa: B007
            system = render_prompt(f"{TASK_SUMMARY}.system",
                                   language_name=LANG_NAMES[tcv.source_lang],
                                   max_chars=max_chars).text  # fmt: skip
            user = render_prompt(
                f"{TASK_SUMMARY}.user", job_context=job_context(job),
                facts_text=facts_text(self.cv, self.facts), summary=tcv.summary.original,
                feedback=feedback, missing=", ".join(self.missing),
                instructions=self.opts.instructions.strip(),
            ).text  # fmt: skip
            try:
                out = self._structured(_SummaryOut, system, user, TASK_SUMMARY,
                                       self.opts.temperature_write)  # fmt: skip
            except LLMError as exc:
                self.notes.append(f"Resumen: LLM no disponible ({type(exc).__name__}); se deja "
                                  "el original.")  # fmt: skip
                return
            text = " ".join(str(getattr(out, "text", "")).split())
            last = [v for v in self.validator.check_text(text, sc, "summary")
                    if v.severity == "error"]  # fmt: skip
            if not last:
                tcv.summary.text, tcv.summary.status = text, "rewritten"
                adapted = True
                break
            feedback = feedback_text(last)
        if adapted:
            self._outcome(tcv.summary, "summary", "rewritten", attempt, [])
        else:
            self._outcome(tcv.summary, "summary", "fallback", attempt, last)
        if translate:
            tsc = self.validator.scope("summary", tcv.summary.original, translated=True)
            self._run_group("translate", [_Pending(tcv.summary, "summary", tsc, max_chars,
                                                   tcv.summary.text)], tcv.lang, job)  # fmt: skip

    # ------------------------------------------------------------------ bullets y auxiliares

    def texts(self, tcv: TailoredCV, job: JobInfo) -> None:
        """`full`: reformula los bullets técnicos en el idioma del maestro. Si cambia el idioma,
        después traduce (fielmente) bullets y textos auxiliares."""
        translate = tcv.lang != tcv.source_lang
        rewrite = self.opts.mode == "full"
        if not (translate or rewrite):
            return
        entries = [e for e in [*tcv.experience, *tcv.projects] if e.bullets]
        if self.llm is None:
            for e in entries:
                if translate or (rewrite and getattr(e, "technical", True)):
                    for b in e.bullets:
                        self._outcome(b, "bullet", "fallback", 0, [], "sin LLM")
            return
        if rewrite:
            for e in entries:
                if getattr(e, "technical", True):  # la experiencia no técnica no se adapta
                    items = [self._pending(b, "bullet", False) for b in e.bullets]
                    self._run_group("rewrite", items, tcv.source_lang, job)
        if not translate:
            return
        for e in entries:
            items = [self._pending(b, "bullet", True, source=b.text) for b in e.bullets]
            self._run_group("translate", items, tcv.lang, job)
        aux = [self._pending(t, kind, True) for _, kind, t in tcv.iter_texts()
               if kind not in ("bullet", "summary") and t.original.strip()]  # fmt: skip
        for i in range(0, len(aux), 12):
            self._run_group("translate", aux[i : i + 12], tcv.lang, job)

    def _pending(self, t: TText, kind: str, translate: bool, source: str = "") -> _Pending:
        n0 = len(t.original)
        cap = max(int(n0 * 1.6), n0 + 40)
        if kind == "bullet":
            sc = self.validator.bullet_scope(t.key, translated=translate)
            cap = min(cap, max(self.validator.limits.bullet_max_chars, n0))
        elif kind == "description":
            pid = t.key.removeprefix("desc:")
            proj = next((p for p in self.cv.projects if p.id == pid), None)
            sc = self.validator.scope(kind, t.original, proj.tech if proj else (),
                                      translated=translate)  # fmt: skip
        else:
            sc = self.validator.scope(kind, t.original, translated=translate)
        return _Pending(t, kind, sc, cap, source or t.original)

    def _run_group(self, mode: str, items: list[_Pending], lang: Lang, job: JobInfo) -> None:
        pending = {p.text.key: p for p in items}
        attempts: dict[str, int] = dict.fromkeys(pending, 0)
        system = render_prompt(f"{TASK_BULLETS}.system", mode=mode,
                               language_name=LANG_NAMES[lang]).text  # fmt: skip
        ctx_text = job_context(job, with_description=False) if mode == "rewrite" else ""
        for _ in range(self.opts.max_retries + 1):
            if not pending:
                break
            keys = list(pending)
            user = render_prompt(
                f"{TASK_BULLETS}.user", mode=mode, job_context=ctx_text,
                missing=", ".join(self.missing) if mode == "rewrite" else "",
                instructions=self.opts.instructions.strip() if mode == "rewrite" else "",
                items=[{"key": k, "text": pending[k].source,
                        "max_chars": pending[k].max_chars,
                        "feedback": "; ".join(v.reason for v in pending[k].last)}
                       for k in keys],
            ).text  # fmt: skip
            for k in keys:
                attempts[k] += 1
            try:
                out = self._structured(_items_model(keys), system, user, TASK_BULLETS,
                                       self.opts.temperature_write)  # fmt: skip
            except LLMError as exc:
                self.notes.append(f"Textos: LLM no disponible ({type(exc).__name__}).")
                break
            got = {it.key: " ".join(it.text.split()) for it in out.items}  # type: ignore[attr-defined]
            for k in keys:
                p = pending[k]
                text = got.get(k)
                if text is None:
                    p.last = [Violation("missing", k, "", "el modelo no devolvió este elemento")]
                    continue
                errs = [v for v in self.validator.check_text(text, p.scope, k)
                        if v.severity == "error"]  # fmt: skip
                if errs:
                    p.last = errs
                    continue
                was_rewritten = p.text.status == "rewritten"
                p.text.text = text
                if text == p.text.original:
                    p.text.status = "original"
                elif mode == "rewrite" or was_rewritten:
                    p.text.status = "rewritten"  # reformulado (y quizá traducido después)
                else:
                    p.text.status = "translated"
                self._outcome(p.text, p.kind, p.text.status, attempts[k], [])
                del pending[k]
        for k, p in pending.items():
            self._outcome(p.text, p.kind, "fallback", attempts[k], p.last)

    def _outcome(self, t: TText, kind: str, status: str, attempts: int,
                 violations: list[Violation], why: str = "") -> None:  # fmt: skip
        if status == "fallback":
            t.text, t.status = t.original, "fallback"
        vs = [{"rule": v.rule, "reason": v.reason} for v in violations]
        if why:
            vs.append({"rule": "fallback", "reason": why})
        prev = self._outcomes.get(t.key)
        total = attempts + (prev.attempts if prev else 0)
        self._outcomes[t.key] = TextOutcome(t.key, kind, status, total, vs)


# --------------------------------------------------------------------------- orquestación


def tailor_cv(
    who: Candidate,
    job: JobInfo,
    validator: CVValidator,
    llm: LLMClient | None,
    opts: TailorOptions,
    progress: Callable[[str], None] | None = None,
) -> TailorResult:
    cv, facts, aliases, ctx = who.cv, who.facts, who.aliases, who.ctx
    lang = opts.lang or offer_lang(job)
    tcv = base_from_master(cv, job.id, lang, opts.mode)
    tcv.source_lang = source_lang(cv)
    weights, keywords = required_tech(ctx, job)
    rel = compute_relevance(cv, aliases, weights, keywords)
    t = Tailor(cv, facts, aliases, ctx, validator, llm if opts.use_llm else None, opts)
    t.missing = missing_offer_terms(ctx, job)

    if progress:
        progress("Seleccionando contenido…")
    sel = t.select(job)
    if sel and sel.get("summary_variant_id"):
        sv = next(s for s in cv.summary_variants if s.id == sel["summary_variant_id"])
        tcv.summary = TText(key="summary", text=sv.text, original=sv.text)
        tcv.summary_source_id = sv.id
    elif len(cv.summary_variants) > 1:
        # Reglas: la variante cuyas tags/tecnologías encajan más con la oferta.
        def score(s: Any) -> float:
            techs = set(detect_technologies(aliases, s.text))
            tags = {norm_key(x) for x in s.tags}
            kw = {norm_key(k) for k in keywords}
            return sum(weights.get(x, 0.0) for x in techs) + len(tags & kw)

        sv = max(cv.summary_variants, key=score)
        tcv.summary = TText(key="summary", text=sv.text, original=sv.text)
        tcv.summary_source_id = sv.id
    apply_selection(tcv, rel, weights, aliases, sel or {})

    if progress:
        progress("Adaptando el resumen…")
    t.summary(tcv, job)
    if progress:
        progress("Reformulando/traduciendo textos…" if opts.mode == "full" else "Textos…")
    t.texts(tcv, job)
    if tcv.lang != tcv.source_lang and t.llm is None:
        t.notes.append("Sin LLM no se traduce: el contenido queda en el idioma del CV maestro.")
    return TailorResult(
        cv=tcv,
        relevance=rel,
        required=weights,
        selection_source="llm" if sel else "rules",
        outcomes=t.outcomes,
        notes=t.notes,
        llm_calls=t.calls,
    )
