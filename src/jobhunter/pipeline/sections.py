"""Texto plano de una oferta → apartados (Sobre el puesto, Responsabilidades, Requisitos…).

Puro y determinista: no reescribe nada, solo reconoce encabezados (ES/EN), agrupa y convierte
bloques densos en listas. El único texto que añade la presentación son los títulos canónicos.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

ABOUT, RESPONSIBILITIES, REQUIREMENTS, NICE = "about", "responsibilities", "requirements", "nice"
STACK, BENEFITS, COMPANY, OTHER = "stack", "benefits", "company", "other"

# El orden de este diccionario es el orden en que se muestran los apartados.
SECTION_TITLES = {
    ABOUT: "Sobre el puesto",
    RESPONSIBILITIES: "Responsabilidades",
    REQUIREMENTS: "Requisitos",
    NICE: "Se valorará",
    STACK: "Stack tecnológico",
    BENEFITS: "Beneficios",
    COMPANY: "Sobre la empresa",
    OTHER: "Proceso y otros datos",
}
_LIST_SECTIONS = frozenset({RESPONSIBILITIES, REQUIREMENTS, NICE, BENEFITS})

# Se prueban en orden contra el encabezado ya plegado (sin tildes, emojis ni puntuación final).
_HEADINGS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(pattern))
    for kind, pattern in (
        (NICE, r"nice[- ]to[- ]haves?( skills)?|bonus( points)?( for| if.*)?|"
               r"preferred( qualifications| skills| experience)?|(se )?valorable|se valorara|"
               r"deseable|requisitos (deseables|valorables)|(sumas|suma) puntos.*|extra points|"
               r"good to have|it'?s a plus( if.*)?"),
        (RESPONSIBILITIES, r"(key |your |main |job )?responsibilities|responsabilidades|"
               r"(tus |principales )?funciones|cuales (seran|serian) tus funciones|"
               r"what (you'll|you will|youll) (do|be doing|build)\b.*|what will you (do|be doing)|"
               r"what would you do\b.*|que (haras|vas a hacer)|(tu )?dia a dia|"
               r"(your )?day[- ]to[- ]day|(tus )?tareas|tasks|"
               r"in this role,? you( will|'ll)?"),
        (REQUIREMENTS, r"(minimum |basic |technical |job |key )?requirements|"
               r"requisitos( minimos| imprescindibles| tecnicos| del puesto)?|"
               r"(minimum |basic |required )?qualifications|required (skills|experience)|"
               r"what (we are|we're|were) looking for|what we look for|what are we looking for|"
               r"(que|a quien) buscamos|que necesitas\b.*|about you|who you are|"
               r"what you('ll| will|ll)? (bring|need)\b.*|must[- ]haves?( skills)?|"
               r"what makes you a (great )?fit|(tu )?perfil( buscado| requerido| ideal)?|"
               r"experiencia( requerida| y conocimientos)?|conocimientos( requeridos)?|"
               r"experience|skills|debes tener experiencia en|que (es lo que )?valoramos|"
               r"you have|formacion( requerida| y experiencia)?"),
        (STACK, r"((the|our) )?(tech(nology|nical)? )?stack( tecnologico| tecnico)?|"
               r"stack tecnologico|tecnologias( que (usamos|utilizamos))?|"
               r"our technologies|herramientas"),
        (BENEFITS, r"(our |your )?(benefits|perks)\b.*|(los )?beneficios.*|"
               r"(que |what )(te )?(ofrecemos|we offer|we can offer)|we offer|(te )?ofrecemos|"
               r"compensation\b.*|why (you'll|you will|youll) (love|thrive)\b.*|why join\b.*|"
               r"y con nosotros podras disfrutar de|retribucion|condiciones"),
        (ABOUT, r"(about|sobre) (the |this )?(role|position|job|opportunity)|"
               r"sobre (el puesto|la posicion|la oferta|el rol|la vacante|el proyecto)|"
               r"(the )?(role|opportunity)|(role|position|job) (overview|description|summary)|"
               r"descripcion( del (empleo|puesto)| de la oferta)?|el (puesto|proyecto)|"
               r"(cual sera )?tu (mision|reto)|(your |the )?mission|mision|"
               r"what is the role|overview|your role|tu rol"),
        (OTHER, r"((interview|hiring|recruitment|selection) )process|about the process|"
               r"proceso de seleccion|important security notice.*|notice to .*|"
               r"ai transparency.*|diversity\b.*|equal opportunit.*|how we work|"
               r"a quick note.*|protect yourself.*"),
        (COMPANY, r"about( us| the (company|team)| [a-z0-9.]{2,20})|"
               r"sobre (nosotros|la empresa|el equipo)|who we are|quienes somos|"
               r"(company description|descripcion de la empresa)|conocenos|meet the team|"
               r"our (company|story|team)"),
    )
)  # fmt: skip

_BULLET = re.compile(r"^(?:[•▪●◦‣·✓✔✅➡▶►]️?\s*|[-*–]\s+|\d{1,2}[.)]\s+)")
_INLINE_BULLET = re.compile(r"\s+[•▪●‣]\s*")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])")
_MAX_HEADING = 70
_LONG_PARAGRAPH = 420
_LONG_ITEM = 240


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.replace("’", "'"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _bare(line: str) -> str:
    """Encabezado sin emojis, símbolos ni puntuación en los extremos."""
    return re.sub(r"^[^\w]+|[^\w)]+$", "", _fold(line)).strip()


def heading_kind(line: str) -> str | None:
    """Tipo de apartado si la línea entera es un encabezado conocido."""
    line = line.strip()
    if not line or len(line) > _MAX_HEADING or _BULLET.match(line) or line.endswith((".", ",")):
        return None
    bare = _bare(line)
    for kind, pattern in _HEADINGS:
        if pattern.fullmatch(bare):
            return kind
    return None


def inline_heading(line: str) -> tuple[str, str] | None:
    """«Requisitos: Java y SQL» → (tipo, resto)."""
    head, sep, rest = line.partition(":")
    if not sep or not rest.strip() or len(head) > 40:
        return None
    kind = heading_kind(head)
    return (kind, rest.strip()) if kind else None


def looks_like_heading(line: str, after_blank: bool) -> bool:
    """Encabezado no reconocido: línea corta sin cifras que abre un bloque."""
    line = line.strip()
    if not line or len(line) > 60 or _BULLET.match(line) or line.endswith((".", ",", ";")):
        return False
    return not any(c.isdigit() for c in line) and (line.endswith((":", "?")) or after_blank)


@dataclass(frozen=True)
class Line:
    text: str
    section: str  # apartado en el que cae
    is_heading: bool = False


def iter_lines(text: str) -> Iterable[Line]:
    """Líneas no vacías con su apartado; un encabezado desconocido cierra «se valorará»
    y «beneficios» para no tratar como opcional lo que viene después."""
    section, blank = ABOUT, True
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            blank = True
            continue
        kind = heading_kind(line)
        inline = None if kind else inline_heading(line)
        if kind:
            section = kind
            yield Line(line, section, True)
        elif inline:
            section = inline[0]
            yield Line(inline[1], section)
        else:
            if section in (NICE, BENEFITS) and looks_like_heading(line, blank):
                section = OTHER
            yield Line(line, section)
        blank = False


# --------------------------------------------------------------------------- estructura


@dataclass
class Block:
    kind: str  # "p" | "ul" | "h" (subtítulo)
    items: list[str] = field(default_factory=list)


@dataclass
class Section:
    kind: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def title(self) -> str:
        return SECTION_TITLES[self.kind]


@dataclass
class _Raw:
    text: str
    bullet: bool
    after_blank: bool


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text) if s.strip()]


def _chunks(text: str) -> list[str]:
    """Parte un párrafo muy denso en párrafos de pocas frases."""
    if len(text) <= _LONG_PARAGRAPH:
        return [text]
    out, cur = [], ""
    for s in _sentences(text):
        if cur and len(cur) + len(s) > _LONG_PARAGRAPH * 0.7:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    return [*out, cur] if cur else out


def _blocks(kind: str, lines: list[_Raw]) -> list[Block]:
    has_bullets = any(r.bullet for r in lines)
    as_list = kind in _LIST_SECTIONS and not has_bullets
    out: list[Block] = []

    def add(block_kind: str, items: list[str]) -> None:
        if block_kind == "ul" and out and out[-1].kind == "ul":
            out[-1].items.extend(items)
        else:
            out.append(Block(block_kind, items))

    for i, r in enumerate(lines):
        if r.bullet:
            add("ul", [r.text])
            continue
        before_list = i + 1 < len(lines) and lines[i + 1].bullet
        if len(r.text) <= _MAX_HEADING and (
            r.text.endswith((":", "?")) or (before_list and looks_like_heading(r.text, True))
        ):
            add("h", [r.text.rstrip(":")])
        elif as_list:
            items = _sentences(r.text) if len(r.text) > _LONG_ITEM else [r.text]
            add("ul", [x.rstrip(";") for x in items])
        else:
            for p in _chunks(r.text):
                add("p", [p])
    return out


def parse_sections(text: str) -> list[Section]:
    """Apartados en el orden canónico; los repetidos se juntan y los vacíos se omiten."""
    found: dict[str, list[_Raw]] = {}
    section, blank = ABOUT, True
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if not line:
            blank = True
            continue
        kind = heading_kind(line)
        if kind:
            section, blank = kind, True
            continue
        inline = inline_heading(line)
        if inline:
            section, line = inline
        parts = [p.strip() for p in _INLINE_BULLET.split(line)]
        for i, part in enumerate(parts):
            if not part:
                continue
            m = _BULLET.match(part)
            body = part[m.end():].strip() if m else part
            if body:
                listed = bool(m) or i > 0 or (len(parts) > 1 and section in _LIST_SECTIONS)
                found.setdefault(section, []).append(_Raw(body, listed, blank))
                blank = False
    return [Section(k, _blocks(k, found[k])) for k in SECTION_TITLES if k in found]
