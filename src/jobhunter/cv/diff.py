"""`cv_diff.md`: diferencias legibles entre el CV maestro y el CV adaptado."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from jobhunter.cv.labels import LABELS
from jobhunter.cv.schema import MasterCV
from jobhunter.cv.tailored import SECTIONS, TailoredCV, TText

_STATUS = {
    "rewritten": "reformulado",
    "translated": "traducido",
    "fallback": "**original (la versión generada no pasó la validación)**",
    "original": "sin cambios",
    "edited": "editado a mano",
}


def _text_change(t: TText) -> list[str]:
    if t.status in ("rewritten", "translated", "edited") and t.changed:
        return [f"  - antes: {t.original}", f"  + ahora: {t.text}"]
    if t.status == "fallback":
        return [f"  = {t.text}  ← {_STATUS['fallback']}"]
    return []


def build_diff(master: MasterCV, tcv: TailoredCV, meta: dict[str, Any] | None = None) -> str:
    """Markdown con lo que cambia el CV adaptado respecto al maestro, sección a sección."""
    meta = meta or {}
    out = [f"# Cambios del CV adaptado · oferta #{tcv.job_id}", ""]
    if meta.get("title"):
        out.append(f"Oferta: **{meta['title']}** — {meta.get('company', '')}")
    out.append(f"Modo `{tcv.mode}` · idioma `{tcv.lang}` (CV maestro en `{tcv.source_lang}`)")
    out.append("")
    out += _section_order(tcv)
    out += _summary(master, tcv)
    out += _skills(master, tcv)
    out += _entries("Experiencia", master.experience, tcv.experience,
                    lambda e: f"{e.role} | {e.company}")  # fmt: skip
    if master.projects:
        out += _entries("Proyectos", master.projects, tcv.projects, lambda e: e.name)
    out += _other_texts(tcv)
    out += _omitted(tcv)
    out.append("Empresas, cargos, fechas, centros y titulaciones se copian del CV maestro sin "
               "cambios (lo comprueba el validador).")  # fmt: skip
    return "\n".join(out) + "\n"


def _section_order(tcv: TailoredCV) -> list[str]:
    labels = LABELS["es"]
    base = list(SECTIONS)
    if tcv.section_order == base:
        return ["## Orden de secciones", "- sin cambios", ""]
    return [
        "## Orden de secciones",
        "- maestro: " + " → ".join(labels[s] for s in base),
        "- adaptado: " + " → ".join(labels[s] for s in tcv.section_order),
        "",
    ]


def _summary(master: MasterCV, tcv: TailoredCV) -> list[str]:
    out = ["## Resumen"]
    if tcv.summary is None:
        out.append("- (el CV maestro no tiene resumen)")
    else:
        if len(master.summary_variants) > 1:
            out.append(f"- variante elegida: `{tcv.summary_source_id}`")
        out += _text_change(tcv.summary) or ["- sin cambios"]
    return [*out, ""]


def _skills(master: MasterCV, tcv: TailoredCV) -> list[str]:
    out = ["## Competencias técnicas"]
    t_groups = [g.id for g in tcv.skills]
    if [g.id for g in master.skills] != t_groups:
        names = {g.id: g.category for g in master.skills}
        out.append("- orden de grupos: " + " → ".join(names[g] for g in t_groups))
    hl = [i.name for g in tcv.skills for i in g.items if i.highlighted]
    out.append("- destacadas (las pide la oferta): " + (", ".join(hl) if hl else "ninguna"))
    return [*out, ""]


def _bullet_changes(master_entry: Any, entry: Any) -> list[str]:
    """Bullets que cambian de posición o de texto dentro de una experiencia o proyecto."""
    m_bul = [b.id for b in master_entry.bullets]
    lines: list[str] = []
    for pos, b in enumerate(entry.bullets, 1):
        old = m_bul.index(b.key) + 1 if b.key in m_bul else None
        moved = old is not None and old != pos
        change = _text_change(b)
        if not (moved or change):
            continue
        head = f"- bullet `{b.key}`"
        if moved:
            head += f": posición {old} → {pos}"
        if b.status in ("rewritten", "translated", "edited"):
            head += f" ({_STATUS[b.status]})"
        lines.append(head)
        lines.extend(change)
    return lines


def _entries(
    title: str, master_entries: list[Any], t_entries: list[Any], name: Callable[[Any], str]
) -> list[str]:
    out = [f"## {title}"]
    m_order = [e.id for e in master_entries]
    t_order = [e.id for e in t_entries]
    if title == "Proyectos" and [i for i in m_order if i in t_order] != t_order:
        out.append("- orden: " + " → ".join(name(e) for e in t_entries))
    changed = False
    for e in t_entries:
        m = next(x for x in master_entries if x.id == e.id)
        lines = _bullet_changes(m, e)
        if lines:
            changed = True
            out.append(f"### {name(e)}")
            out.extend(lines)
    if not changed:
        out.append("- sin cambios en los bullets")
    return [*out, ""]


def _other_texts(tcv: TailoredCV) -> list[str]:
    others = [(p, t) for p, k, t in tcv.iter_texts()
              if k not in ("bullet", "summary") and t.status != "original"]  # fmt: skip
    if not others:
        return []
    out = ["## Otros textos"]
    for path, t in others:
        out.append(f"- `{path}`")
        out += _text_change(t)
    return [*out, ""]


def _omitted(tcv: TailoredCV) -> list[str]:
    out = ["## Omitido por espacio"]
    if tcv.omitted:
        out += [f"- {o.kind} `{o.id}`: {o.reason}" for o in tcv.omitted]
    else:
        out.append("- nada")
    return [*out, ""]
