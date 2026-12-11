"""Entrevista para enriquecer el CV maestro con información real que el PDF no muestra.

- `build_questions(cv)`: preguntas deterministas a partir de los huecos (sin LLM).
- `add_bullet`, `add_project`, `add_entry`: añaden mis respuestas al YAML conservando
  comentarios y ediciones a mano (ruamel), con ids nuevos y únicos, y validan el resultado
  antes de escribir. Nunca se añaden cifras que yo no haya confirmado: el texto se guarda tal
  cual lo doy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ruamel.yaml.comments import CommentedSeq

from jobhunter.cv.aliases import TechAliases, get_aliases
from jobhunter.cv.facts import extract_numbers
from jobhunter.cv.importer import slug
from jobhunter.cv.schema import CVError, MasterCV, is_technical, parse_master_cv
from jobhunter.cv.yamlio import dumps, load_rt, to_commented, write_atomic


@dataclass
class Question:
    target: str  # ruta o id al que se refiere
    text: str
    priority: int = 2  # 1 = crítica (bullets/proyectos), 2 = útil, 3 = opcional


def _period(start: str, end: str) -> str:
    return f"{start or '?'}–{end or '?'}"


def build_questions(cv: MasterCV) -> list[Question]:
    """Preguntas para completar el CV maestro, de la más a la menos importante (1 → 3)."""
    q = [
        *_ask_experience(cv),
        *_ask_projects(cv),
        *_ask_bullet_tech(cv),
        *_ask_education(cv),
        *_ask_profile(cv),
        *_ask_numbers(cv),
    ]
    return sorted(q, key=lambda x: x.priority)  # estable: respeta el orden dentro de cada nivel


def _non_tech(cv: MasterCV) -> set[str]:
    return {x.id for x in cv.experience if not is_technical(x)}


def _ask_experience(cv: MasterCV) -> list[Question]:
    out = []
    for x in cv.experience:
        where = f"{x.role or 'tu puesto'} en {x.company or '?'} ({_period(x.start, x.end)})"
        if is_technical(x) and len(x.bullets) < 3:
            out.append(Question(x.id, f"{where}: ¿qué tareas concretas hiciste? Para cada una: "
                                "qué construiste, con qué tecnologías y para qué servía. (Solo "
                                "cifras que puedas confirmar.)", 1))  # fmt: skip
    has_internship = any(
        "fct" in (x.role + x.company).lower() or "práctic" in x.role.lower()
        or "intern" in x.role.lower() for x in cv.experience
    )  # fmt: skip
    if not has_internship:
        out.append(Question("experience", "¿Hiciste FCT/prácticas que no aparezcan en el CV? "
                            "Empresa, fechas, puesto, qué hiciste y con qué tecnologías.", 1))
    return out


def _ask_projects(cv: MasterCV) -> list[Question]:
    out = []
    if len(cv.projects) < 3:
        out.append(Question("projects", "¿Tienes proyectos propios, de clase, el proyecto "
                            "final/TFG o de hackathons que no estén en el CV? Para cada uno: "
                            "nombre, qué hace, tu papel, tecnologías, enlace (GitHub/demo) y "
                            "fechas.", 1))  # fmt: skip
    for p in cv.projects:
        if not p.bullets or not p.description:
            out.append(Question(p.id, f"Proyecto «{p.name}»: ¿qué problema resuelve y qué parte "
                                "hiciste tú? ¿Con qué tecnologías? ¿Tiene enlace?", 1))  # fmt: skip
    return out


def _ask_bullet_tech(cv: MasterCV) -> list[Question]:
    non_tech = _non_tech(cv)
    return [
        Question(b.id, f"«{b.text}»: ¿qué tecnologías usaste ahí?", 2)
        for _path, parent, b in cv.iter_bullets()
        if not b.tech and parent not in non_tech
    ]


def _ask_education(cv: MasterCV) -> list[Question]:
    return [
        Question(e.id, f"{e.degree or 'Tus estudios'} ({_period(e.start, e.end)}): ¿proyecto "
                 "final, nota media, asignaturas o logros que quieras destacar?", 2)
        for e in cv.education
        if not e.details
    ]  # fmt: skip


def _ask_profile(cv: MasterCV) -> list[Question]:
    """Certificaciones, variantes del resumen, skills sin respaldo e idiomas."""
    out = []
    if not cv.certifications:
        out.append(Question("certifications",
                            "¿Cursos o certificaciones (nombre, emisor, fecha, enlace)?", 2))
    if len(cv.summary_variants) < 2:
        out.append(Question("summary_variants", "¿A qué tipo de puesto apuntas (backend, "
                            "frontend, fullstack, datos…)? Dame 2–3 frases tuyas para cada "
                            "enfoque y las guardo como variantes del resumen.", 2))  # fmt: skip
    used = {t.lower() for t in cv.used_tech()}
    for name in cv.skills_needing_evidence():
        if name.lower() not in used:
            out.append(Question("skills", f"Tienes «{name}» en skills: ¿en qué proyecto o "
                                "experiencia lo usaste? (Si en ninguno, ¿lo mantenemos?)", 2))
    if not cv.languages:
        out.append(Question("languages",
                            "¿Qué idiomas hablas y con qué nivel (certificado si lo hay)?", 2))
    return out


def _ask_numbers(cv: MasterCV) -> list[Question]:
    """Hasta 3 bullets técnicos sin ninguna cifra."""
    non_tech = _non_tech(cv)
    plain = [b for _p, par, b in cv.iter_bullets()
             if par not in non_tech and not extract_numbers(b.text)]  # fmt: skip
    return [
        Question(b.id, f"«{b.text}»: ¿hay un dato verificable (nº de usuarios, pantallas, tests, "
                 "% de mejora)? Solo si es exacto; si no, lo dejamos así.", 3)
        for b in plain[:3]
    ]  # fmt: skip


# --------------------------------------------------------------------------- escritura


def _ids_in(data: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(data, dict):
        if isinstance(data.get("id"), str):
            out.add(data["id"])
        for v in data.values():
            out |= _ids_in(v)
    elif isinstance(data, list):
        for v in data:
            out |= _ids_in(v)
    return out


def _new_id(used: set[str], prefix: str, base: str = "") -> str:
    candidate = f"{prefix}_{slug(base)}" if base else prefix
    if candidate not in used:
        return candidate
    n = 2
    while f"{candidate}_{n}" in used:
        n += 1
    return f"{candidate}_{n}"


def _save(path: Path, root: Any, aliases: TechAliases) -> MasterCV:
    text = dumps(root)
    import yaml

    cv = parse_master_cv(yaml.safe_load(text), aliases)  # valida antes de escribir
    write_atomic(path, text)
    return cv


def _find(root: Any, entry_id: str) -> tuple[str, Any]:
    for section in ("experience", "projects"):
        for item in root.get(section) or []:
            if item.get("id") == entry_id:
                return section, item
    raise CVError(f"No hay ninguna experiencia ni proyecto con id '{entry_id}'.")


def add_bullet(
    path: Path,
    parent_id: str,
    text: str,
    tech: list[str],
    tags: list[str] | None = None,
    aliases: TechAliases | None = None,
) -> str:
    """Añade un bullet a una experiencia o proyecto. Devuelve el id nuevo."""
    aliases = aliases or get_aliases()
    root = load_rt(path)
    _section, item = _find(root, parent_id)
    bullets = item.get("bullets")
    if bullets is None:
        bullets = item["bullets"] = CommentedSeq()
    used = _ids_in(root)
    n = len(bullets) + 1
    new_id = _new_id(used, f"{parent_id}_b{n}")
    bullets.append(
        to_commented({"id": new_id, "text": text.strip(), "tech": list(tech), "tags": tags or []})
    )
    _save(path, root, aliases)
    return new_id


@dataclass
class NewProject:
    """Proyecto que se añade al CV maestro. `bullets`: (texto, tecnologías) de cada logro."""

    name: str
    description: str
    tech: list[str]
    url: str = ""
    start: str = ""
    end: str = ""
    bullets: list[tuple[str, list[str]]] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


def add_project(path: Path, new: NewProject, *, aliases: TechAliases | None = None) -> str:
    """Añade el proyecto con ids nuevos (conserva los comentarios del YAML) y devuelve su id."""
    aliases = aliases or get_aliases()
    root = load_rt(path)
    used = _ids_in(root)
    prj_id = _new_id(used, "prj", new.name)
    used.add(prj_id)
    bl = []
    for i, (text, btech) in enumerate(new.bullets, 1):
        bid = _new_id(used, f"{prj_id}_b{i}")
        used.add(bid)
        bl.append({"id": bid, "text": text.strip(), "tech": list(btech), "tags": []})
    project = {
        "id": prj_id, "name": new.name.strip(), "url": new.url,
        "description": new.description.strip(), "start": new.start, "end": new.end,
        "bullets": bl, "tech": list(new.tech), "tags": list(new.tags),
    }  # fmt: skip
    if root.get("projects") is None:
        root["projects"] = CommentedSeq()
    root["projects"].append(to_commented(project))
    _save(path, root, aliases)
    return prj_id


_PREFIX = {
    "education": "edu", "experience": "exp", "certifications": "cert",
    "summary_variants": "sum", "skills": "sk",
}  # fmt: skip


def add_entry(
    path: Path, section: str, entry: dict[str, Any], aliases: TechAliases | None = None
) -> str | None:
    """Añade un elemento a una sección (education, experience, certifications, languages…)."""
    aliases = aliases or get_aliases()
    root = load_rt(path)
    entry = dict(entry)
    new_id = None
    if section in _PREFIX and "id" not in entry:
        base = entry.get("name") or entry.get("company") or entry.get("degree") or ""
        new_id = entry["id"] = _new_id(_ids_in(root), _PREFIX[section], str(base))
    if root.get(section) is None:
        root[section] = CommentedSeq()
    root[section].append(to_commented(entry))
    _save(path, root, aliases)
    return new_id or entry.get("id")


def remove_review_mark(path: Path, line: int) -> None:
    """Quita la marca `# REVISAR…` de una línea (tras confirmar el dato)."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    idx = line - 1
    if not (0 <= idx < len(lines)) or "REVISAR" not in lines[idx]:
        raise CVError(f"La línea {line} no tiene una marca REVISAR.")
    content = lines[idx]
    hash_pos = content.rfind("#", 0, content.find("REVISAR"))
    kept = content[:hash_pos].rstrip() if hash_pos >= 0 else content.rstrip()
    # comentario fusionado "otro | REVISAR: …": conservar la parte que no es REVISAR
    prefix = content[hash_pos:content.find("REVISAR")] if hash_pos >= 0 else ""
    other = prefix.lstrip("# ").removesuffix("| ").strip(" |")
    if other:
        kept += "  # " + other
    lines[idx] = kept + ("\n" if content.endswith("\n") else "")
    write_atomic(path, "".join(lines))

