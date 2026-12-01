"""`cv_diff.md`: diferencias legibles entre el CV maestro y el CV adaptado."""

from __future__ import annotations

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
    meta = meta or {}
    L = LABELS["es"]
    out = [f"# Cambios del CV adaptado · oferta #{tcv.job_id}", ""]
    if meta.get("title"):
        out.append(f"Oferta: **{meta['title']}** — {meta.get('company', '')}")
    out.append(f"Modo `{tcv.mode}` · idioma `{tcv.lang}` (CV maestro en `{tcv.source_lang}`)")
    out.append("")

    out.append("## Orden de secciones")
    base = [s for s in SECTIONS]
    if tcv.section_order != base:
        out.append("- maestro: " + " → ".join(L[s] for s in base))
        out.append("- adaptado: " + " → ".join(L[s] for s in tcv.section_order))
    else:
        out.append("- sin cambios")
    out.append("")

    out.append("## Resumen")
    if tcv.summary is None:
        out.append("- (el CV maestro no tiene resumen)")
    else:
        if len(master.summary_variants) > 1:
            out.append(f"- variante elegida: `{tcv.summary_source_id}`")
        lines = _text_change(tcv.summary)
        out += lines or ["- sin cambios"]
    out.append("")

    out.append("## Competencias técnicas")
    m_groups = [g.id for g in master.skills]
    t_groups = [g.id for g in tcv.skills]
    if m_groups != t_groups:
        names = {g.id: g.category for g in master.skills}
        out.append("- orden de grupos: " + " → ".join(names[g] for g in t_groups))
    hl = [i.name for g in tcv.skills for i in g.items if i.highlighted]
    out.append("- destacadas (las pide la oferta): " + (", ".join(hl) if hl else "ninguna"))
    out.append("")

    def entries(title: str, master_entries: list[Any], t_entries: list[Any], name: Any) -> None:
        out.append(f"## {title}")
        m_order = [e.id for e in master_entries]
        t_order = [e.id for e in t_entries]
        if title == "Proyectos" and [i for i in m_order if i in t_order] != t_order:
            out.append("- orden: " + " → ".join(name(e) for e in t_entries))
        changed = False
        for e in t_entries:
            m = next(x for x in master_entries if x.id == e.id)
            m_bul = [b.id for b in m.bullets]
            lines: list[str] = []
            for pos, b in enumerate(e.bullets, 1):
                old = m_bul.index(b.key) + 1 if b.key in m_bul else None
                moved = old is not None and old != pos
                change = _text_change(b)
                if moved or change:
                    head = f"- bullet `{b.key}`"
                    if moved:
                        head += f": posición {old} → {pos}"
                    if b.status in ("rewritten", "translated", "edited"):
                        head += f" ({_STATUS[b.status]})"
                    lines.append(head)
                    lines.extend(change)
            if lines:
                changed = True
                out.append(f"### {name(e)}")
                out.extend(lines)
        if not changed:
            out.append("- sin cambios en los bullets")
        out.append("")

    entries("Experiencia", master.experience, tcv.experience, lambda e: f"{e.role} | {e.company}")
    if master.projects:
        entries("Proyectos", master.projects, tcv.projects, lambda e: e.name)

    others = [(p, t) for p, k, t in tcv.iter_texts()
              if k not in ("bullet", "summary") and t.status != "original"]  # fmt: skip
    if others:
        out.append("## Otros textos")
        for path, t in others:
            out.append(f"- `{path}`")
            out += _text_change(t)
        out.append("")

    out.append("## Omitido por espacio")
    if tcv.omitted:
        out += [f"- {o.kind} `{o.id}`: {o.reason}" for o in tcv.omitted]
    else:
        out.append("- nada")
    out.append("")
    out.append("Empresas, cargos, fechas, centros y titulaciones se copian del CV maestro sin "
               "cambios (lo comprueba el validador).")  # fmt: skip
    return "\n".join(out) + "\n"
