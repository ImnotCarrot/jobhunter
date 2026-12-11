"""`jobhunter cv import`: CV en PDF -> data/master_cv.yaml (borrador a revisar).

1. PyMuPDF: texto (orden de lectura) + PNG de cada página (data/output/cv_pages/).
2. LLM local con salida estructurada (`ImportedCV`): copia literal, nada inventado.
3. Post-proceso determinista: ids estables, normalización de tecnologías, comprobación de
   anclaje (todo valor debe aparecer en el texto del PDF; si no, `# REVISAR`) y validación
   contra `MasterCV`.
4. YAML con comentarios `# REVISAR` (ruamel), sin sobrescribir sin `force`.

Nunca se registra contenido del CV en los logs: solo recuentos.
"""

from __future__ import annotations

import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from rapidfuzz import fuzz

from jobhunter.cv.aliases import TechAliases, get_aliases, norm_key
from jobhunter.cv.schema import DATE_RE, PRESENT, Basics, CVError, parse_master_cv
from jobhunter.cv.yamlio import (
    add_review_comment,
    count_review_marks,
    dumps,
    to_commented,
    write_atomic,
)
from jobhunter.llm.base import LLMClient
from jobhunter.log import get_logger
from jobhunter.prompts import render_prompt

log = get_logger("cv.import")

TASK = "cv_import"
GROUNDED_THRESHOLD = 90
_MONTHS = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "aug": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12,
    "dec": 12,
}  # fmt: skip


# --------------------------------------------------------------------------- esquema LLM


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImpBullet(_M):
    text: str = Field(description="Texto literal del punto, sin reformular")
    tech: list[str] = Field(description="Tecnologías mencionadas en ese punto")


class ImpEducation(_M):
    institution: str
    degree: str
    area: str
    location: str
    start: str = Field(description="YYYY o YYYY-MM; vacío si no aparece")
    end: str = Field(description="YYYY o YYYY-MM, 'present' si sigue en curso; vacío si no aparece")
    details: list[str]


class ImpExperience(_M):
    company: str
    role: str
    location: str
    start: str = Field(description="YYYY o YYYY-MM; vacío si no aparece")
    end: str = Field(description="YYYY o YYYY-MM, 'present' si sigue; vacío si no aparece")
    bullets: list[ImpBullet]


class ImpProject(_M):
    name: str
    url: str
    description: str
    tech: list[str]
    bullets: list[ImpBullet]


class ImpSkillGroup(_M):
    category: str
    items: list[str]


class ImpLanguage(_M):
    lang: str
    level: str


class ImpCertification(_M):
    name: str
    issuer: str
    date: str = Field(description="YYYY o YYYY-MM; vacío si no aparece")


class ReviewFlag(_M):
    path: str = Field(description="Ruta del campo, p. ej. experience[0].start")
    reason: str = Field(description="Por qué es dudoso o inferido")


class ImportedCV(_M):
    basics: Basics
    summary: str = Field(description="Texto literal del perfil/resumen; vacío si no hay")
    education: list[ImpEducation]
    experience: list[ImpExperience]
    projects: list[ImpProject]
    skills: list[ImpSkillGroup]
    languages: list[ImpLanguage]
    certifications: list[ImpCertification]
    review: list[ReviewFlag] = Field(
        description="Campos inferidos o con baja confianza (rutas sobre este mismo objeto)"
    )


# --------------------------------------------------------------------------- PDF


@dataclass
class PdfExtract:
    text: str
    pages: list[Path]


def extract_pdf(pdf: Path, pages_dir: Path, dpi: int = 150) -> PdfExtract:
    import pymupdf

    if not pdf.is_file():
        raise CVError(f"No existe {pdf}.")
    pages_dir.mkdir(parents=True, exist_ok=True)
    for old in pages_dir.glob("page-*.png"):
        old.unlink()
    texts, pngs = [], []
    try:
        doc = pymupdf.open(pdf)
    except Exception as exc:  # noqa: BLE001
        raise CVError(f"No se pudo abrir el PDF ({type(exc).__name__}).") from None
    with doc:
        for i, page in enumerate(doc, 1):
            texts.append(page.get_text("text", sort=True))
            out = pages_dir / f"page-{i}.png"
            page.get_pixmap(dpi=dpi).save(out)
            pngs.append(out)
    text = "\n".join(texts).strip()
    if len(text) < 50:
        raise CVError(
            "El PDF casi no tiene texto seleccionable (¿es un escaneo?). "
            "Acción: exporta el CV como PDF con texto o crea data/master_cv.yaml a mano."
        )
    return PdfExtract(text=text, pages=pngs)


def find_input_pdf(input_dir: Path) -> Path:
    pdfs = sorted(input_dir.glob("*.pdf"))
    if len(pdfs) == 1:
        return pdfs[0]
    if not pdfs:
        raise CVError(f"No hay ningún PDF en {input_dir}. Acción: indica la ruta del PDF.")
    raise CVError(f"Hay {len(pdfs)} PDF en {input_dir}. Acción: indica cuál importar.")


# --------------------------------------------------------------------------- anclaje


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("-\n", "").lower()
    s = re.sub(r"[‐-―−]", "-", s)  # guiones tipográficos
    s = s.replace("’", "'").replace("“", '"').replace("”", '"')
    return " ".join(s.split())


class Grounder:
    """¿Aparece un valor en el texto del PDF? (normalizado y difuso)."""

    def __init__(self, pdf_text: str, aliases: TechAliases) -> None:
        self.text = _fold(pdf_text)
        self.compact = norm_key(self.text)
        self.aliases = aliases

    def has(self, value: str) -> bool:
        v = _fold(value)
        if not v:
            return True
        if v in self.text:
            return True
        if len(v) >= 4 and fuzz.partial_ratio(v, self.text) >= GROUNDED_THRESHOLD:
            return True
        return len(v) >= 6 and norm_key(v) in self.compact

    def has_tech(self, name: str) -> bool:
        if self._word(name):
            return True
        canonical = self.aliases.normalize(name)
        return any(self._word(n) for n in [canonical, *self.aliases.aliases_for(canonical)])

    def _word(self, name: str) -> bool:
        n = _fold(name)
        if not n:
            return False
        pattern = r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9+#])"
        return re.search(pattern, self.text) is not None

    def has_date(self, value: str) -> bool:
        """El año debe aparecer; si hay mes, también (número o nombre del mes)."""
        if not value or value == PRESENT:
            return True
        parts = value.split("-")
        if parts[0] not in self.text:
            return False
        if len(parts) == 1:
            return True
        month = int(parts[1])
        names = [k for k, m in _MONTHS.items() if m == month]
        patterns = [rf"(?<!\d)0?{month}\s*[/.-]\s*{parts[0]}", rf"(?<!\d){parts[0]}\s*[/.-]\s*0?{month}(?!\d)"]  # noqa: E501
        patterns += [rf"\b{n}[a-z]*\.?\s*(de\s+)?{parts[0]}" for n in names]
        return any(re.search(p, self.text) for p in patterns)


# --------------------------------------------------------------------------- conversión


def slug(value: str, max_len: int = 24) -> str:
    v = unicodedata.normalize("NFKD", value)
    v = "".join(c for c in v if not unicodedata.combining(c)).lower()
    v = re.sub(r"[^a-z0-9]+", "_", v).strip("_")
    return v[:max_len].rstrip("_") or "item"


class _Ids:
    def __init__(self) -> None:
        self.used: set[str] = set()

    def make(self, prefix: str, base: str) -> str:
        candidate = f"{prefix}_{slug(base)}" if base else prefix
        n, out = 2, candidate
        while out in self.used:
            out = f"{candidate}_{n}"
            n += 1
        self.used.add(out)
        return out


def _norm_date(value: str, *, end: bool) -> tuple[str, bool]:
    """(fecha normalizada, válida). Inválida -> ('', False)."""
    v = value.strip()
    if not v:
        return "", True
    if end and v.lower() in {"present", "presente", "actualidad", "actual", "now", "current"}:
        return PRESENT, True
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})", v)
    if m:
        v = f"{m.group(1)}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{4})", v)
    if m:
        v = f"{m.group(2)}-{int(m.group(1)):02d}"
    return (v, True) if DATE_RE.match(v) else ("", False)


@dataclass
class Conversion:
    data: dict
    flags: list[tuple[str, str]] = field(default_factory=list)  # (ruta en master, motivo)


def _map_review_path(path: str) -> str:
    """Ruta sobre ImportedCV -> ruta sobre el YAML maestro."""
    path = path.strip().removeprefix("$.").removeprefix("cv.")
    if path.startswith("summary"):
        return "summary_variants[0].text"
    m = re.match(r"skills\[(\d+)\]\.items\[(\d+)\]$", path)
    if m:
        return f"skills[{m.group(1)}].items[{m.group(2)}].name"
    return path


_NOT_FOUND = "no aparece en el PDF"


class _Converter:
    """Pasa el CV que devuelve el LLM al formato del YAML maestro, sección a sección.

    Cada valor se comprueba contra el texto del PDF; lo que no aparece se anota en `flags`
    (acabará como `# REVISAR` en el YAML).
    """

    def __init__(self, pdf_text: str, aliases: TechAliases) -> None:
        self.g = Grounder(pdf_text, aliases)
        self.aliases = aliases
        self.ids = _Ids()
        self.flags: list[tuple[str, str]] = []

    # ------------------------------------------------------------------ comprobaciones

    def check(self, path: str, value: str) -> None:
        if value and not self.g.has(value):
            self.flags.append((path, _NOT_FOUND))

    def techs(self, path: str, values: list[str]) -> list[str]:
        """Tecnologías normalizadas («JS» → «JavaScript»), marcando las que no están en el PDF."""
        out = []
        for t in values:
            if not t.strip():
                continue
            out.append(self.aliases.normalize(t))
            if not self.g.has_tech(t):
                self.flags.append((f"{path}[{len(out) - 1}]", f"{_NOT_FOUND} (tecnología)"))
        return out

    def date(self, path: str, value: str, *, end: bool) -> str:
        v, ok = _norm_date(value, end=end)
        if not ok:
            self.flags.append((path.rsplit(".", 1)[0], f"fecha no interpretable ('{value}')"))
        elif v and not self.g.has_date(v):
            self.flags.append((path, "fecha inferida: no aparece así en el PDF"))
        return v

    def bullets(self, path: str, owner_id: str, bullets: list) -> list[dict]:
        out = []
        for j, bl in enumerate(bullets):
            self.check(f"{path}.bullets[{j}].text", bl.text)
            out.append({
                "id": self.ids.make(owner_id, f"b{j + 1}"),
                "text": bl.text.strip(),
                "tech": self.techs(f"{path}.bullets[{j}].tech", bl.tech),
                "tags": [],
            })  # fmt: skip
        return out

    # ------------------------------------------------------------------ secciones

    def basics(self, imported: ImportedCV) -> dict:
        b = imported.basics
        for key in ("name", "label", "email", "phone", "location"):
            self.check(f"basics.{key}", getattr(b, key))
        for key in ("github", "linkedin", "portfolio"):
            self.check(f"basics.links.{key}", getattr(b.links, key))
        return b.model_dump()

    def summary_variants(self, imported: ImportedCV) -> list[dict]:
        if not imported.summary.strip():
            return []
        self.check("summary_variants[0].text", imported.summary)
        return [{"id": self.ids.make("sum", "main"), "text": imported.summary.strip(), "tags": []}]

    def education(self, imported: ImportedCV) -> list[dict]:
        out = []
        for i, e in enumerate(imported.education):
            p = f"education[{i}]"
            for key in ("institution", "degree", "area", "location"):
                self.check(f"{p}.{key}", getattr(e, key))
            for j, d in enumerate(e.details):
                self.check(f"{p}.details[{j}]", d)
            out.append({
                "id": self.ids.make("edu", e.degree or e.institution),
                "institution": e.institution, "degree": e.degree, "area": e.area,
                "location": e.location,
                "start": self.date(f"{p}.start", e.start, end=False),
                "end": self.date(f"{p}.end", e.end, end=True),
                "details": [d for d in e.details if d.strip()],
            })  # fmt: skip
        return out

    def experience(self, imported: ImportedCV) -> list[dict]:
        out = []
        for i, x in enumerate(imported.experience):
            p = f"experience[{i}]"
            for key in ("company", "role", "location"):
                self.check(f"{p}.{key}", getattr(x, key))
            exp_id = self.ids.make("exp", x.company or x.role)
            bullets = self.bullets(p, exp_id, x.bullets)
            out.append({
                "id": exp_id, "company": x.company, "role": x.role, "location": x.location,
                "start": self.date(f"{p}.start", x.start, end=False),
                "end": self.date(f"{p}.end", x.end, end=True),
                "bullets": bullets,
            })  # fmt: skip
        return out

    def projects(self, imported: ImportedCV) -> list[dict]:
        out = []
        for i, pr in enumerate(imported.projects):
            p = f"projects[{i}]"
            for key in ("name", "url", "description"):
                self.check(f"{p}.{key}", getattr(pr, key))
            prj_id = self.ids.make("prj", pr.name)
            bullets = self.bullets(p, prj_id, pr.bullets)
            out.append({
                "id": prj_id, "name": pr.name, "url": pr.url, "description": pr.description,
                "bullets": bullets, "tech": self.techs(f"{p}.tech", pr.tech), "tags": [],
            })  # fmt: skip
        return out

    def skills(self, imported: ImportedCV) -> list[dict]:
        out = []
        for i, sg in enumerate(imported.skills):
            items = []
            for t in sg.items:
                if not t.strip():
                    continue
                items.append({"name": self.aliases.normalize(t)})
                if not self.g.has_tech(t):
                    self.flags.append((f"skills[{i}].items[{len(items) - 1}].name", _NOT_FOUND))
            self.check(f"skills[{i}].category", sg.category)
            out.append({"id": self.ids.make("sk", sg.category or f"grupo{i + 1}"),
                        "category": sg.category, "items": items})  # fmt: skip
        return out

    def languages(self, imported: ImportedCV) -> list[dict]:
        out = []
        for i, la in enumerate(imported.languages):
            self.check(f"languages[{i}].lang", la.lang)
            self.check(f"languages[{i}].level", la.level)
            out.append({"lang": la.lang, "level": la.level})
        return out

    def certifications(self, imported: ImportedCV) -> list[dict]:
        out = []
        for i, c in enumerate(imported.certifications):
            p = f"certifications[{i}]"
            self.check(f"{p}.name", c.name)
            self.check(f"{p}.issuer", c.issuer)
            out.append({
                "id": self.ids.make("cert", c.name), "name": c.name, "issuer": c.issuer,
                "date": self.date(f"{p}.date", c.date, end=False), "url": "",
            })  # fmt: skip
        return out


def convert(imported: ImportedCV, pdf_text: str, aliases: TechAliases) -> Conversion:
    c = _Converter(pdf_text, aliases)
    data = {
        "basics": c.basics(imported),
        "summary_variants": c.summary_variants(imported),
        "education": c.education(imported),
        "experience": c.experience(imported),
        "projects": c.projects(imported),
        "skills": c.skills(imported),
        "languages": c.languages(imported),
        "certifications": c.certifications(imported),
    }
    for rf in imported.review:  # lo que el propio LLM marcó como dudoso
        c.flags.append((_map_review_path(rf.path), rf.reason.strip() or "dudoso según el LLM"))
    return Conversion(data=data, flags=c.flags)


# --------------------------------------------------------------------------- orquestación


@dataclass
class ImportResult:
    yaml_path: Path
    pages: list[Path]
    counts: dict[str, int]
    review_marks: int
    backup: Path | None = None
    prompt_version: str = ""


def build_messages(pdf_text: str) -> tuple[str, str, str]:
    system = render_prompt(f"{TASK}.system")
    user = render_prompt(f"{TASK}.user", cv_text=pdf_text)
    return system.text, user.text, f"{system.version}+{user.version}"


def import_cv(
    client: LLMClient,
    pdf: Path,
    out_yaml: Path,
    pages_dir: Path,
    *,
    force: bool = False,
    aliases: TechAliases | None = None,
    model_name: str = "",
) -> ImportResult:
    if out_yaml.exists() and not force:
        raise CVError(
            f"Ya existe {out_yaml}. No se sobrescribe para no perder tus cambios. "
            "Acción: usa --force (se guardará una copia .bak)."
        )
    aliases = aliases or get_aliases()
    extract = extract_pdf(pdf, pages_dir)
    system, user, version = build_messages(extract.text)
    imported = client.generate_structured(ImportedCV, system, user, task=TASK)
    conv = convert(imported, extract.text, aliases)
    parse_master_cv(conv.data, aliases)  # debe cumplir el esquema antes de escribir

    root = to_commented(conv.data)
    placed = 0
    for path, reason in conv.flags:
        placed += add_review_comment(root, path, reason)
    root.yaml_set_start_comment(
        "CV maestro (fuente de verdad). Generado con `jobhunter cv import` "
        f"el {datetime.now():%Y-%m-%d %H:%M} (modelo {model_name or '?'}, prompt {version}).\n"
        "Revisa los campos con un comentario REVISAR y borra la marca cuando estén bien.\n"
        "Valida con `jobhunter cv validate`."
    )
    text = dumps(root)

    backup = None
    if out_yaml.exists():
        backup = out_yaml.with_name(out_yaml.name + f".{datetime.now():%Y%m%d-%H%M%S}.bak")
        shutil.copy2(out_yaml, backup)
    write_atomic(out_yaml, text)

    d = conv.data
    counts = {
        "education": len(d["education"]),
        "experience": len(d["experience"]),
        "projects": len(d["projects"]),
        "bullets": sum(len(x["bullets"]) for x in d["experience"] + d["projects"]),
        "skills": sum(len(s["items"]) for s in d["skills"]),
        "languages": len(d["languages"]),
        "certifications": len(d["certifications"]),
    }
    review_marks = len(count_review_marks(text))
    log.info("cv_imported", review_marks=review_marks, prompt_version=version, **counts)
    return ImportResult(out_yaml, extract.pages, counts, review_marks, backup, version)
