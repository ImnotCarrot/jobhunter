"""Carta de presentación: borrador → autocrítica → revisión → validación (docs/COVER_LETTER.md).

1. Borrador (`letter_draft`) con la oferta, la nota, la voz y el CV YA ADAPTADO a la oferta.
2. El validador determinista revisa el borrador; su informe entra en la autocrítica
   (`letter_critique`), que devuelve problemas concretos (cita + qué falla + arreglo).
3. Revisión (`letter_revise`) aplicando esos problemas.
4. Validación final. Si falla: hasta `max_retries` revisiones más con las violaciones como
   feedback. Si sigue fallando, se devuelve la mejor versión (menos errores) y quien llama no
   exporta el PDF/DOCX.
El LLM se inyecta (`LLMClient`): todo se prueba con `FakeLLMClient`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict

from jobhunter.cv.tailor import LANG_NAMES, JobInfo
from jobhunter.cv.tailored import Lang, TailoredCV
from jobhunter.cv.validate import ValidationReport
from jobhunter.letter.model import LetterBody, count_words
from jobhunter.letter.validate import LetterValidator, feedback_text, title_variants
from jobhunter.llm.base import LLMClient
from jobhunter.llm.errors import LLMError
from jobhunter.log import get_logger
from jobhunter.prompts import render_prompt

log = get_logger("letter.generate")

TASK_DRAFT = "letter_draft"
TASK_CRITIQUE = "letter_critique"
TASK_REVISE = "letter_revise"
TASKS = (TASK_DRAFT, TASK_CRITIQUE, TASK_REVISE)


class LetterGenerationError(Exception):
    """No se pudo generar la carta (LLM caído…); mensaje con la acción a seguir."""


class CritiqueIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote: str
    problem: str
    fix: str


class Critique(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issues: list[CritiqueIssue]


@dataclass(frozen=True)
class LetterContext:
    job: JobInfo
    lang: Lang
    tailored: TailoredCV
    voice: str = ""
    note: str = ""
    tone: str = ""
    missing: list[str] = field(default_factory=list)  # requisitos que no tengo
    availability: str = ""
    banned: list[str] = field(default_factory=list)
    min_words: int = 200
    max_words: int = 300


@dataclass(frozen=True)
class LetterOptions:
    max_retries: int = 2
    temperature_draft: float = 0.6
    temperature_critique: float = 0.2
    temperature_revise: float = 0.5
    use_cache: bool = True


@dataclass
class Stage:
    stage: str  # draft | revise | retry
    words: int
    errors: list[dict[str, str]]


@dataclass
class LetterResult:
    body: LetterBody
    report: ValidationReport
    draft: LetterBody
    critique: list[dict[str, str]] = field(default_factory=list)
    stages: list[Stage] = field(default_factory=list)
    llm_calls: int = 0
    notes: list[str] = field(default_factory=list)


def prompt_versions() -> str:
    refs = []
    for task in TASKS:
        s = render_prompt(f"{task}.system", **_dummy_system()).version
        u = render_prompt(f"{task}.user", **_dummy_user()).version
        refs.append(f"{task}@{s}+{u}")
    return ",".join(refs)


def _dummy_system() -> dict[str, Any]:
    return {
        "min_words": 200,
        "target": 250,
        "max_words": 300,
        "job_title": "",
        "company": "",
        "language": "es",
        "banned": [],
        "language_name": "español",
        "tone": "",
        "voice": "",
        "words": 0,
    }


def _dummy_user() -> dict[str, Any]:
    return {
        "offer": "",
        "note": "",
        "cv": "",
        "candidate": "",
        "missing": "",
        "draft": "",
        "validator": "",
        "issues": "",
        "min_words": 200,
        "target": 250,
        "max_words": 300,
        "words": 0,
    }


# --------------------------------------------------------------------------- contexto


def offer_text(job: JobInfo, max_chars: int = 3000) -> str:
    lines = [f"Puesto: {job.title}", f"Empresa: {job.company}"]
    r = job.req
    if r is not None:
        if r.must_have_skills:
            lines.append("Obligatorio: " + ", ".join(r.must_have_skills))
        if r.nice_to_have_skills:
            lines.append("Valorable: " + ", ".join(r.nice_to_have_skills))
        if r.key_responsibilities:
            lines.append("Tareas: " + "; ".join(r.key_responsibilities))
        if r.remote_type:
            lines.append(f"Modalidad: {r.remote_type}")
        if r.location:
            lines.append(f"Ubicación: {r.location}")
    desc = job.description.strip()
    if desc:
        cut = desc[:max_chars]
        lines.append("Texto de la oferta:\n" + cut + ("…" if len(desc) > max_chars else ""))
    return "\n".join(lines)


def cv_text(tcv: TailoredCV) -> str:
    """CV adaptado en su orden e idioma (lo que el candidato envía junto a la carta)."""
    out: list[str] = []
    if tcv.basics.label:
        out.append(f"Titular: {tcv.basics.label.text}")
    if tcv.summary:
        out.append(f"Resumen: {tcv.summary.text}")
    for x in tcv.experience:
        out.append(f"Experiencia: {x.display_role} en {x.company} ({x.start}–{x.end})")
        out += [f"  - {b.text}" for b in x.bullets]
    for p in tcv.projects:
        desc = f": {p.description.text}" if p.description else ""
        tech = f" [{', '.join(p.tech)}]" if p.tech else ""
        out.append(f"Proyecto {p.name}{desc}{tech}")
        out += [f"  - {b.text}" for b in p.bullets]
    for e in tcv.education:
        out.append(f"Formación: {e.degree}, {e.institution} ({e.start}–{e.end})")
        out += [f"  - {d.text}" for d in e.details]
    for g in tcv.skills:
        items = [f"{i.name} (solo formación)" if i.training else i.name for i in g.items]
        out.append(f"{g.category.text}: {', '.join(items)}")
    if tcv.languages:
        out.append(
            "Idiomas: " + ", ".join(f"{la.lang.text} ({la.level.text})" for la in tcv.languages)
        )
    for c in tcv.certifications:
        out.append(f"Certificación: {c.name}")
    return "\n".join(out)


def candidate_text(tcv: TailoredCV, availability: str) -> str:
    lines = [f"Nombre: {tcv.basics.name}"]
    if tcv.basics.location:
        lines.append(f"Ubicación: {tcv.basics.location}")
    lines += [f"Dato: {e.text}" for e in tcv.basics.extras]
    lines.append(
        f"Disponibilidad: {availability}"
        if availability
        else "Disponibilidad: (no indicada; no la menciones salvo que esté en el CV)"
    )
    return "\n".join(lines)


def letter_as_text(body: LetterBody) -> str:
    return body.full_text


def _normalize(body: LetterBody, name: str, lang: str) -> LetterBody:
    """Saludo, párrafos y despedida en su sitio; sin mi nombre en la despedida (lo pone la
    plantilla)."""
    sign = body.sign_off
    if name.strip():
        pat = r"[\s,]*".join(re.escape(w) for w in name.split())
        sign = re.sub(pat, "", sign, flags=re.I).strip(" \t")
        sign = re.sub(r"[\s,]+$", ",", sign) if sign else sign
    paragraphs = list(body.paragraphs)
    greeting = body.greeting
    # Cierre dentro de la despedida («…podemos hablar cuando os venga bien. Un saludo,»): el
    # texto pasa a ser el último párrafo y se queda solo la fórmula.
    if count_words(sign) > 6:
        parts = [x for x in re.split(r"(?<=[.!?])\s+", sign) if x.strip()]
        last = parts[-1] if parts and count_words(parts[-1]) <= 5 else ""
        rest = " ".join(parts[:-1] if last else parts).strip()
        if rest:
            paragraphs.append(rest)
        sign = last
    # Saludo con texto detrás («Hola, equipo: Os escribo…»): el texto va al primer párrafo.
    m = re.match(r"(.{3,100}?:)\s+(\S.*)$", greeting) or re.match(
        r"(.{3,60}?,)\s+(\S.*[.!?])$", greeting
    )
    if m and count_words(m.group(2)) > 6:
        greeting = m.group(1)
        paragraphs = [m.group(2), *paragraphs] if not paragraphs else [
            f"{m.group(2)} {paragraphs[0]}", *paragraphs[1:]]  # fmt: skip
    if not sign.strip(" ,."):
        sign = "Un saludo," if lang == "es" else "Best regards,"
    return body.model_copy(update={"sign_off": sign, "paragraphs": paragraphs,
                                   "greeting": greeting})  # fmt: skip


# --------------------------------------------------------------------------- generación


class _Gen:
    def __init__(
        self, ctx: LetterContext, llm: LLMClient, validator: LetterValidator, opts: LetterOptions
    ) -> None:
        self.ctx, self.llm, self.validator, self.opts = ctx, llm, validator, opts
        self.calls = 0
        self.name = ctx.tailored.basics.name
        job = ctx.job
        self.sys_vars = {
            "min_words": ctx.min_words,
            "max_words": ctx.max_words,
            "target": (ctx.min_words + ctx.max_words) // 2,
            "job_title": title_variants(job.title)[-1],
            "company": job.company,
            "language": ctx.lang,
            "banned": ctx.banned,
            "language_name": LANG_NAMES[ctx.lang],
            "tone": ctx.tone,
            "voice": ctx.voice.strip(),
        }
        self.user_vars = {
            "offer": offer_text(job),
            "note": ctx.note.strip(),
            "cv": cv_text(ctx.tailored),
            "candidate": candidate_text(ctx.tailored, ctx.availability),
            "missing": ", ".join(ctx.missing),
            "min_words": ctx.min_words,
            "max_words": ctx.max_words,
            "target": (ctx.min_words + ctx.max_words) // 2,
        }

    def _call(self, schema: type[BaseModel], task: str, temperature: float, **extra: Any) -> Any:
        words = extra.pop("words", 0)
        system = render_prompt(f"{task}.system", **self.sys_vars, words=words).text
        user = render_prompt(
            f"{task}.user",
            **self.user_vars,
            **{"draft": "", "validator": "", "issues": "", "words": words, **extra},
        ).text
        self.calls += 1
        return self.llm.generate_structured(
            schema, system, user, task=task, temperature=temperature, use_cache=self.opts.use_cache
        )

    def draft(self) -> LetterBody:
        out = self._call(LetterBody, TASK_DRAFT, self.opts.temperature_draft)
        return _normalize(
            LetterBody.model_validate(out.model_dump()).clean(), self.name, self.ctx.lang
        )

    def critique(self, body: LetterBody, rep: ValidationReport) -> list[CritiqueIssue]:
        out = self._call(
            Critique,
            TASK_CRITIQUE,
            self.opts.temperature_critique,
            draft=letter_as_text(body),
            validator=feedback_text(rep),
            words=body.word_count(),
        )
        return list(out.issues)

    def revise(self, body: LetterBody, issues: str) -> LetterBody:
        out = self._call(
            LetterBody,
            TASK_REVISE,
            self.opts.temperature_revise,
            draft=letter_as_text(body),
            issues=issues,
            words=body.word_count(),
        )
        return _normalize(
            LetterBody.model_validate(out.model_dump()).clean(), self.name, self.ctx.lang
        )


def _issues_text(issues: list[CritiqueIssue], rep: ValidationReport) -> str:
    lines = []
    for i in issues:
        q = f"«{i.quote.strip()}»: " if i.quote.strip() else ""
        lines.append(f"- {q}{i.problem.strip()} → {i.fix.strip()}")
    fb = feedback_text(rep)
    if fb:
        lines.append("Del verificador automático (obligatorio corregir):")
        lines.append(fb)
    return "\n".join(lines)


def _stage(name: str, body: LetterBody, rep: ValidationReport) -> Stage:
    return Stage(
        name,
        body.word_count(),
        [{"rule": v.rule, "reason": v.reason, "text": v.text} for v in rep.errors],
    )


def generate_letter(
    ctx: LetterContext,
    llm: LLMClient,
    validator: LetterValidator,
    opts: LetterOptions | None = None,
    progress: Callable[[str], None] | None = None,
) -> LetterResult:
    opts = opts or LetterOptions()
    g = _Gen(ctx, llm, validator, opts)
    notes: list[str] = []

    if progress:
        progress("Escribiendo el borrador…")
    try:
        draft = g.draft()
    except LLMError as exc:
        raise LetterGenerationError(
            f"No se pudo escribir el borrador con el LLM ({type(exc).__name__}: {exc})."
        ) from None
    rep = validator.check(draft)
    stages = [_stage("draft", draft, rep)]

    if progress:
        progress("Autocrítica…")
    critique: list[CritiqueIssue] = []
    try:
        critique = g.critique(draft, rep)
    except LLMError as exc:
        notes.append(
            f"Autocrítica no disponible ({type(exc).__name__}); se revisa solo con el "
            "informe del validador."
        )

    best, best_rep = draft, rep
    current, issues = draft, _issues_text(critique, rep)
    for attempt in range(opts.max_retries + 1):
        if progress:
            progress(
                "Revisando la carta…"
                if attempt == 0
                else f"Corrigiendo (reintento {attempt}/{opts.max_retries})…"
            )
        try:
            revised = g.revise(current, issues)
        except LLMError as exc:
            notes.append(f"Revisión no disponible ({type(exc).__name__}).")
            break
        rev_rep = validator.check(revised)
        stages.append(_stage("revise" if attempt == 0 else "retry", revised, rev_rep))
        # La mejor versión: menos errores; a igualdad, la más reciente (aplica la crítica).
        if len(rev_rep.errors) <= len(best_rep.errors):
            best, best_rep = revised, rev_rep
        if rev_rep.ok:
            break
        if best_rep.ok:
            notes.append("La revisión introducía errores: se mantiene la versión anterior, "
                         "que sí pasa la validación.")  # fmt: skip
            break
        current = revised
        issues = "Del verificador automático (obligatorio corregir):\n" + feedback_text(rev_rep)
        short = ctx.min_words - revised.word_count()
        if short > 0:
            issues += (
                f"\n- La carta se ha quedado corta: AÑADE al menos {short + 20} palabras "
                "sin quitar nada que esté bien. Desarrolla los párrafos 2 y 3 con otros "
                "hechos concretos de <cv_del_candidato> (más tareas de las prácticas o del "
                "proyecto, la formación) y relaciónalos con tareas concretas de <oferta>."
            )

    if not best_rep.ok:
        notes.append(
            f"La carta no pasa la validación tras {len(stages) - 1} revisión(es): "
            "se marcan las frases con problemas."
        )
    log.info(
        "letter generated",
        ok=best_rep.ok,
        calls=g.calls,
        words=best.word_count(),
        errors=len(best_rep.errors),
        warnings=len(best_rep.warnings),
    )
    return LetterResult(
        body=best,
        report=best_rep,
        draft=draft,
        critique=[i.model_dump() for i in critique],
        stages=stages,
        llm_calls=g.calls,
        notes=notes,
    )
