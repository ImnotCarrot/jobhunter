"""Esquema del CV maestro (`data/master_cv.yaml`), ver docs/CV_TAILORING.md.

- Cada elemento referenciable tiene un `id` estable (`^[a-z0-9_]+$`), único en todo el CV.
- Fechas: `YYYY`, `YYYY-MM` o `YYYY-MM-DD`; `end` admite `present`. Vacío = desconocido.
- Tecnologías (`tech`, `skills.items.name`) normalizadas con el diccionario de alias.
- Los errores nunca incluyen valores (el CV es personal): solo rutas y motivo.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from jobhunter.cv.aliases import TechAliases, get_aliases

ID_RE = re.compile(r"^[a-z0-9_]+$")
DATE_RE = re.compile(r"^\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?$")
PRESENT = "present"
_PRESENT_WORDS = {"present", "presente", "actualidad", "actual", "now", "current", "hoy"}


class CVError(Exception):
    """CV maestro inválido o ilegible. Mensaje sin datos personales."""


# --------------------------------------------------------------------------- tipos


def _to_str(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, int | float):
        return str(int(v))
    return v


def _check_date(v: str) -> str:
    v = v.strip()
    if v and not DATE_RE.match(v):
        raise ValueError("fecha inválida: usa YYYY, YYYY-MM o YYYY-MM-DD")
    return v


def _check_end(v: str) -> str:
    v = v.strip()
    if v.lower() in _PRESENT_WORDS:
        return PRESENT
    return _check_date(v)


StartDate = Annotated[str, BeforeValidator(lambda v: _check_date(_to_str(v)))]
EndDate = Annotated[str, BeforeValidator(lambda v: _check_end(_to_str(v)))]
Text = Annotated[str, BeforeValidator(lambda v: "" if v is None else _to_str(v))]


def date_key(value: str, *, end: bool = False) -> tuple[int, int, int] | None:
    """Clave comparable. Una fecha parcial de fin se interpreta al final del periodo."""
    if not value:
        return None
    if value == PRESENT:
        return (9999, 12, 31)
    parts = [int(p) for p in value.split("-")]
    defaults = [0, 12, 31] if end else [0, 1, 1]
    while len(parts) < 3:
        parts.append(defaults[len(parts)])
    return (parts[0], parts[1], parts[2])


def _normalize_techs(values: list[str], info: ValidationInfo) -> list[str]:
    aliases: TechAliases = (info.context or {}).get("aliases") or get_aliases()
    seen: set[str] = set()
    out = []
    for v in values:
        if not str(v).strip():
            continue
        n = aliases.normalize(str(v))
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _WithId(_Strict):
    id: str

    @field_validator("id")
    @classmethod
    def _id_format(cls, v: str) -> str:
        if not ID_RE.match(v):
            raise ValueError("id inválido: solo minúsculas, dígitos y _")
        return v


class _Period(_Strict):
    start: StartDate = ""
    end: EndDate = ""

    @model_validator(mode="after")
    def _ordered(self) -> _Period:
        s, e = date_key(self.start), date_key(self.end, end=True)
        if s and e and s > e:
            raise ValueError("la fecha de fin es anterior a la de inicio")
        return self


# --------------------------------------------------------------------------- modelos


class Links(_Strict):
    github: Text = ""
    linkedin: Text = ""
    portfolio: Text = ""


class Basics(_Strict):
    name: Text = ""
    label: Text = ""
    email: Text = ""
    phone: Text = ""
    location: Text = ""
    links: Links = Field(default_factory=Links)
    # Datos de cabecera sin campo propio (carné de conducir, disponibilidad…)
    extras: list[Text] = Field(default_factory=list)


class SummaryVariant(_WithId):
    text: Text = ""
    tags: list[str] = Field(default_factory=list)


class Bullet(_WithId):
    text: Text
    tech: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    @field_validator("tech")
    @classmethod
    def _tech(cls, v: list[str], info: ValidationInfo) -> list[str]:
        return _normalize_techs(v, info)


class Education(_WithId, _Period):
    institution: Text = ""
    degree: Text = ""
    area: Text = ""
    location: Text = ""
    details: list[Text] = Field(default_factory=list)


class Period(_Period):
    pass


class Experience(_WithId, _Period):
    company: Text = ""
    role: Text = ""
    location: Text = ""
    # Puesto con periodos discontinuos (p. ej. campañas). start/end = primero/último.
    periods: list[Period] = Field(default_factory=list)
    bullets: list[Bullet] = Field(default_factory=list)

    @model_validator(mode="after")
    def _periods_consistent(self) -> Experience:
        if not self.periods:
            return self
        for a, b in zip(self.periods, self.periods[1:], strict=False):
            ea, sb = date_key(a.end, end=True), date_key(b.start)
            if ea is None or sb is None or ea >= sb:
                raise ValueError("periods debe estar ordenado y sin solapes")
        first, last = self.periods[0].start, self.periods[-1].end
        if not self.start:
            self.start = first
        if not self.end:
            self.end = last
        if (self.start, self.end) != (first, last):
            raise ValueError("start/end deben coincidir con el primer y el último periodo")
        return self


class Project(_WithId, _Period):
    name: Text = ""
    url: Text = ""
    description: Text = ""
    bullets: list[Bullet] = Field(default_factory=list)
    tech: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    @field_validator("tech")
    @classmethod
    def _tech(cls, v: list[str], info: ValidationInfo) -> list[str]:
        return _normalize_techs(v, info)


TRAINING_LEVELS = {"formación", "formacion", "training"}


class SkillItem(_Strict):
    name: str
    level: Text | None = None

    @property
    def is_training(self) -> bool:
        """Conocida por formación, sin uso en un proyecto/experiencia concreto.

        No se le exige respaldo en bullets, y la adaptación no debe presentarla como
        experiencia práctica.
        """
        return (self.level or "").strip().lower() in TRAINING_LEVELS

    @field_validator("name")
    @classmethod
    def _name(cls, v: str, info: ValidationInfo) -> str:
        normalized = _normalize_techs([v], info)
        if not normalized:
            raise ValueError("nombre vacío")
        return normalized[0]


class SkillGroup(_WithId):
    category: Text = ""
    items: list[SkillItem] = Field(default_factory=list)


class Language(_Strict):
    lang: Text
    level: Text = ""


class Certification(_WithId):
    name: Text
    issuer: Text = ""
    date: StartDate = ""
    url: Text = ""


class MasterCV(_Strict):
    basics: Basics = Field(default_factory=Basics)
    summary_variants: list[SummaryVariant] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    skills: list[SkillGroup] = Field(default_factory=list)
    languages: list[Language] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_ids(self) -> MasterCV:
        seen: dict[str, str] = {}
        dupes = []
        for path, id_ in self.iter_ids():
            if id_ in seen:
                dupes.append(f"{seen[id_]} y {path}")
            else:
                seen[id_] = path
        if dupes:
            raise ValueError("ids repetidos en " + "; ".join(dupes))
        return self

    # ------------------------------------------------------------------ recorridos

    def iter_ids(self) -> Iterator[tuple[str, str]]:
        for i, s in enumerate(self.summary_variants):
            yield f"summary_variants[{i}]", s.id
        for i, e in enumerate(self.education):
            yield f"education[{i}]", e.id
        for i, x in enumerate(self.experience):
            yield f"experience[{i}]", x.id
            for j, b in enumerate(x.bullets):
                yield f"experience[{i}].bullets[{j}]", b.id
        for i, p in enumerate(self.projects):
            yield f"projects[{i}]", p.id
            for j, b in enumerate(p.bullets):
                yield f"projects[{i}].bullets[{j}]", b.id
        for i, g in enumerate(self.skills):
            yield f"skills[{i}]", g.id
        for i, c in enumerate(self.certifications):
            yield f"certifications[{i}]", c.id

    def all_ids(self) -> set[str]:
        return {id_ for _, id_ in self.iter_ids()}

    def iter_bullets(self) -> Iterator[tuple[str, str, Bullet]]:
        """(ruta, id del padre, bullet) de experiencia y proyectos."""
        for i, x in enumerate(self.experience):
            for j, b in enumerate(x.bullets):
                yield f"experience[{i}].bullets[{j}]", x.id, b
        for i, p in enumerate(self.projects):
            for j, b in enumerate(p.bullets):
                yield f"projects[{i}].bullets[{j}]", p.id, b

    def iter_texts(self) -> Iterator[tuple[str, str, str]]:
        """(ruta, id de origen, texto) de todo el texto libre del CV."""
        for i, s in enumerate(self.summary_variants):
            if s.text:
                yield f"summary_variants[{i}].text", s.id, s.text
        for i, e in enumerate(self.education):
            for j, d in enumerate(e.details):
                yield f"education[{i}].details[{j}]", e.id, d
        for i, p in enumerate(self.projects):
            if p.description:
                yield f"projects[{i}].description", p.id, p.description
        for path, _parent, b in self.iter_bullets():
            yield f"{path}.text", b.id, b.text

    def used_tech(self) -> dict[str, list[str]]:
        """Tecnología canónica -> ids donde se usa (bullets y proyectos)."""
        out: dict[str, list[str]] = {}
        for _path, _parent, b in self.iter_bullets():
            for t in b.tech:
                out.setdefault(t, []).append(b.id)
        for p in self.projects:
            for t in p.tech:
                out.setdefault(t, []).append(p.id)
        return out

    def skill_names(self) -> list[str]:
        return [item.name for g in self.skills for item in g.items]

    def skills_needing_evidence(self) -> list[str]:
        """Skills que deberían aparecer en algún bullet/proyecto (no las de 'formación')."""
        return [item.name for g in self.skills for item in g.items if not item.is_training]


def is_technical(exp: Experience) -> bool:
    """Experiencia técnica = algún bullet con tecnologías (o sin bullets todavía).

    Los puestos no técnicos (logística, hostelería…) se conservan en el CV, pero no se piden
    tecnologías ni cifras técnicas para ellos.
    """
    return not exp.bullets or any(b.tech for b in exp.bullets)


# --------------------------------------------------------------------------- carga


def format_errors(exc: ValidationError) -> list[str]:
    """Errores con ruta y motivo, sin valores (datos personales)."""
    msgs = {"extra_forbidden": "campo desconocido (¿errata?)", "missing": "campo obligatorio"}
    out = []
    for err in exc.errors():
        loc = ".".join(
            f"[{p}]" if isinstance(p, int) else str(p) for p in err["loc"]
        ).replace(".[", "[") or "(raíz)"
        msg = msgs.get(err["type"], err["msg"].removeprefix("Value error, "))
        out.append(f"{loc}: {msg}")
    return out


def read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise CVError(
            f"No existe {path}. Acción: `jobhunter cv import <tu_cv.pdf>` o crea el YAML a mano."
        )
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (línea {mark.line + 1}, columna {mark.column + 1})" if mark else ""
        raise CVError(f"{path.name}: YAML inválido{where}.") from None
    if not isinstance(data, dict):
        raise CVError(f"{path.name}: el nivel superior debe ser un mapa (basics, experience…).")
    return data


def parse_master_cv(data: dict[str, Any], aliases: TechAliases | None = None) -> MasterCV:
    try:
        return MasterCV.model_validate(data, context={"aliases": aliases or get_aliases()})
    except ValidationError as exc:
        lines = "\n".join(f"  - {m}" for m in format_errors(exc))
        raise CVError(f"El CV maestro no es válido:\n{lines}") from None


def load_master_cv(path: Path, aliases: TechAliases | None = None) -> MasterCV:
    return parse_master_cv(read_yaml(path), aliases)
