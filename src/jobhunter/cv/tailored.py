"""CV adaptado a una oferta (`TailoredCV`): lo que se valida, se renderiza y se guarda en cv.json.

Los campos estructurados (empresa, cargo, fechas, centro, titulación…) se copian del CV maestro
por id; el LLM nunca los produce. Los textos libres guardan su original para el diff y para
volver a él si la validación falla.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from jobhunter.cv.schema import MasterCV

# edited = editado a mano por el candidato (Fase 7).
TextStatus = Literal["original", "rewritten", "translated", "fallback", "edited"]
Mode = Literal["light", "full"]
Lang = Literal["es", "en"]
SECTIONS = ("summary", "skills", "experience", "projects", "education", "languages",
            "certifications")  # fmt: skip


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TText(_M):
    """Texto libre adaptable (bullet, resumen, detalle…)."""

    key: str  # id del bullet o clave estable (label, extra_0, detail:edu_x:0…)
    text: str
    original: str
    status: TextStatus = "original"
    relevance: float = 0.0

    @property
    def changed(self) -> bool:
        return self.text != self.original


class TSkillItem(_M):
    name: str
    highlighted: bool = False
    training: bool = False


class TSkillGroup(_M):
    id: str
    category: TText
    items: list[TSkillItem] = Field(default_factory=list)


class TPeriod(_M):
    start: str = ""
    end: str = ""


class TExperience(_M):
    id: str
    company: str
    role: str
    location: str = ""
    start: str = ""
    end: str = ""
    periods: list[TPeriod] = Field(default_factory=list)
    technical: bool = True
    relevance: float = 0.0
    bullets: list[TText] = Field(default_factory=list)
    # Cargo en el idioma del CV: texto traducido (y validado) cuando la oferta va en otro
    # idioma que el maestro. `role` conserva siempre el cargo exacto del maestro.
    role_text: TText | None = None

    @property
    def display_role(self) -> str:
        return self.role_text.text if self.role_text else self.role


class TProject(_M):
    id: str
    name: str
    url: str = ""
    start: str = ""
    end: str = ""
    description: TText | None = None
    tech: list[str] = Field(default_factory=list)
    relevance: float = 0.0
    bullets: list[TText] = Field(default_factory=list)


class TEducation(_M):
    id: str
    institution: str
    degree: str
    area: str = ""
    location: str = ""
    start: str = ""
    end: str = ""
    details: list[TText] = Field(default_factory=list)


class TLanguage(_M):
    lang: TText
    level: TText


class TCertification(_M):
    id: str
    name: str
    issuer: str = ""
    date: str = ""


class TBasics(_M):
    name: str
    label: TText | None = None
    email: str = ""
    phone: str = ""
    location: str = ""
    links: dict[str, str] = Field(default_factory=dict)
    extras: list[TText] = Field(default_factory=list)


class Omitted(_M):
    id: str
    kind: str  # bullet | project | skill | detail
    reason: str


class TailoredCV(_M):
    job_id: int
    lang: Lang
    source_lang: Lang = "es"
    mode: Mode
    basics: TBasics
    summary: TText | None = None
    summary_source_id: str | None = None
    section_order: list[str] = Field(default_factory=lambda: list(SECTIONS))
    skills: list[TSkillGroup] = Field(default_factory=list)
    experience: list[TExperience] = Field(default_factory=list)
    projects: list[TProject] = Field(default_factory=list)
    education: list[TEducation] = Field(default_factory=list)
    languages: list[TLanguage] = Field(default_factory=list)
    certifications: list[TCertification] = Field(default_factory=list)
    omitted: list[Omitted] = Field(default_factory=list)

    def iter_texts(self) -> list[tuple[str, str, TText]]:
        """(ruta, tipo, texto) de todos los textos libres. tipo ∈ summary, bullet, label…"""
        out: list[tuple[str, str, TText]] = []
        if self.basics.label:
            out.append(("basics.label", "label", self.basics.label))
        for i, e in enumerate(self.basics.extras):
            out.append((f"basics.extras[{i}]", "extra", e))
        if self.summary:
            out.append(("summary", "summary", self.summary))
        for g in self.skills:
            out.append((f"skills[{g.id}].category", "category", g.category))
        for x in self.experience:
            if x.role_text:
                out.append((f"experience[{x.id}].role", "role", x.role_text))
            for b in x.bullets:
                out.append((f"experience[{x.id}].bullets[{b.key}]", "bullet", b))
        for p in self.projects:
            if p.description:
                out.append((f"projects[{p.id}].description", "description", p.description))
            for b in p.bullets:
                out.append((f"projects[{p.id}].bullets[{b.key}]", "bullet", b))
        for e in self.education:
            for d in e.details:
                out.append((f"education[{e.id}].details[{d.key}]", "detail", d))
        for i, la in enumerate(self.languages):
            out.append((f"languages[{i}].lang", "lang", la.lang))
            out.append((f"languages[{i}].level", "lang", la.level))
        return out


def _t(key: str, text: str) -> TText:
    return TText(key=key, text=text, original=text)


def base_from_master(cv: MasterCV, job_id: int, lang: Lang, mode: Mode) -> TailoredCV:
    """CV adaptado "neutro": todo el maestro, en su orden y con sus textos originales."""
    from jobhunter.cv.schema import is_technical

    b = cv.basics
    basics = TBasics(
        name=b.name,
        label=_t("label", b.label) if b.label else None,
        email=b.email,
        phone=b.phone,
        location=b.location,
        links={k: v for k, v in b.links.model_dump().items() if v},
        extras=[_t(f"extra_{i}", e) for i, e in enumerate(b.extras) if e],
    )
    summary = None
    summary_id = None
    if cv.summary_variants:
        s = cv.summary_variants[0]
        summary, summary_id = _t("summary", s.text), s.id
    skills = [
        TSkillGroup(
            id=g.id,
            category=_t(f"cat:{g.id}", g.category),
            items=[TSkillItem(name=i.name, training=i.is_training) for i in g.items],
        )
        for g in cv.skills
    ]
    experience = [
        TExperience(
            id=x.id, company=x.company, role=x.role, location=x.location, start=x.start,
            role_text=_t(f"role:{x.id}", x.role),
            end=x.end, periods=[TPeriod(start=p.start, end=p.end) for p in x.periods],
            technical=is_technical(x),
            bullets=[_t(bl.id, bl.text) for bl in x.bullets],
        )
        for x in cv.experience
    ]  # fmt: skip
    projects = [
        TProject(
            id=p.id, name=p.name, url=p.url, start=p.start, end=p.end,
            description=_t(f"desc:{p.id}", p.description) if p.description else None,
            tech=list(p.tech), bullets=[_t(bl.id, bl.text) for bl in p.bullets],
        )
        for p in cv.projects
    ]  # fmt: skip
    education = [
        TEducation(
            id=e.id, institution=e.institution, degree=e.degree, area=e.area,
            location=e.location, start=e.start, end=e.end,
            details=[_t(f"detail:{e.id}:{i}", d) for i, d in enumerate(e.details) if d],
        )
        for e in cv.education
    ]  # fmt: skip
    languages = [
        TLanguage(lang=_t(f"lang:{i}", la.lang), level=_t(f"level:{i}", la.level))
        for i, la in enumerate(cv.languages)
    ]
    certs = [
        TCertification(id=c.id, name=c.name, issuer=c.issuer, date=c.date)
        for c in cv.certifications
    ]
    return TailoredCV(
        job_id=job_id, lang=lang, mode=mode, basics=basics, summary=summary,
        summary_source_id=summary_id, skills=skills, experience=experience, projects=projects,
        education=education, languages=languages, certifications=certs,
    )  # fmt: skip
