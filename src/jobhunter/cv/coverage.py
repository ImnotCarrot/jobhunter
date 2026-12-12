"""Cobertura honesta de los requisitos de la oferta por el CV adaptado.

Para cada must-have, nice-to-have y palabra clave ATS: si lo tienes (y cómo: directo, solo de
formación, parecido), y si se ve en el CV generado. Lo que no tienes se dice tal cual: nunca se
añaden palabras clave al CV para "cubrir" un requisito.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Literal

from jobhunter.cv.tailored import TailoredCV
from jobhunter.cv.validate import expand_glossary
from jobhunter.pipeline.language import lang_code, lang_level
from jobhunter.pipeline.match import MatchContext, match_skill, unique_names
from jobhunter.pipeline.requirements import JobRequirements
from jobhunter.pipeline.tech import detect_technologies
from jobhunter.text import fold

Kind = Literal["must", "nice", "keyword"]
STATUS_ES = {
    "have": "lo tienes",
    "mentioned": "lo mencionas en tu CV (sin tecnología concreta)",
    "training": "solo de formación",
    "related": "tienes algo parecido",
    "missing": "no lo tienes",
}


@dataclass
class CoverageItem:
    requirement: str
    kind: Kind
    status: str  # have | training | related | mentioned | missing
    via: str | None
    in_cv: bool  # se ve en el CV generado


def visible_text(tcv: TailoredCV) -> str:
    parts = [t.text for _, _, t in tcv.iter_texts()]
    parts += [x.role for x in tcv.experience] + [e.degree for e in tcv.education]
    parts += [i.name for g in tcv.skills for i in g.items]
    parts += [t for p in tcv.projects for t in (p.name, *p.tech)]
    return "\n".join(parts)


def _in_text(term: str, folded: str) -> bool:
    t = fold(term).strip()
    return bool(t) and re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", folded) is not None


def build_coverage(
    ctx: MatchContext,
    req: JobRequirements | None,
    tcv: TailoredCV,
    *,
    job_text: str = "",
    tech_months: int = 0,
    master_text: str = "",
) -> dict[str, Any]:
    """Qué pide la oferta, qué tienes, qué se ve en este CV y qué no tienes (con honestidad)."""
    shown = expand_glossary(fold(visible_text(tcv)))
    master = expand_glossary(fold(master_text))
    items = _coverage_items(ctx, req, job_text, shown, master)
    must_label = "obligatorios" if req is not None else "tecnologías detectadas"
    lines = [
        _summary_line(items, "must", must_label),
        _summary_line(items, "nice", "valorables"),
        _keywords_line(items),
    ]
    # Tienes la skill pero el CV no la muestra (p. ej. recortada por espacio)
    hidden = [i.requirement for i in items if i.status != "missing" and not i.in_cv]
    if hidden:
        lines.append("Las tienes pero no se ven en este CV: " + ", ".join(hidden) + ".")
    years, years_line = _years(req, tech_months)
    langs, lang_lines = _languages(ctx, req)
    lines += [years_line, *lang_lines]
    return {
        "summary": [ln for ln in lines if ln],
        "items": [asdict(i) for i in items],
        "years": years,
        "languages": langs,
        "analyzed": req is not None,
    }


def _coverage_items(
    ctx: MatchContext, req: JobRequirements | None, job_text: str, shown: str, master: str
) -> list[CoverageItem]:
    """Cada requisito de la oferta con su estado (lo tienes, de formación, parecido, no)."""
    if req is None:  # sin análisis: las tecnologías que se detectan en el texto
        detected = detect_technologies(ctx.aliases, job_text)
        groups: list[tuple[list[str], Kind]] = [(detected, "must")]
    else:
        nice = [n for n in req.nice_to_have_skills if n not in req.must_have_skills]
        known = req.must_have_skills + req.nice_to_have_skills
        groups = [
            (req.must_have_skills, "must"),
            (nice, "nice"),
            ([k for k in req.ats_keywords if k not in known], "keyword"),
        ]
    items: list[CoverageItem] = []
    for reqs, kind in groups:
        for r in unique_names(reqs):
            m = match_skill(ctx, r)
            status = m.status
            if status == "missing" and _in_text(r, master):
                status = "mentioned"  # "testing" ↔ "pruebas de un chat"
            in_cv = (m.via is not None and _in_text(m.via, shown)) or _in_text(r, shown)
            items.append(CoverageItem(r, kind, status, m.via, in_cv))
    return items


def _summary_line(items: list[CoverageItem], kind: Kind, label: str) -> str | None:
    """«Cubres 2/5 obligatorios. Parcial: … No lo tienes: …»"""
    sel = [i for i in items if i.kind == kind]
    if not sel:
        return None
    have = [i for i in sel if i.status == "have"]
    line = f"Cubres {len(have)}/{len(sel)} {label}."
    partial = [f"{i.requirement} ({STATUS_ES[i.status]}" + (f": {i.via})" if i.via else ")")
               for i in sel if i.status in ("training", "related", "mentioned")]  # fmt: skip
    missing = [i.requirement for i in sel if i.status == "missing"]
    if partial:
        line += " Parcial: " + ", ".join(partial) + "."
    if missing:
        line += " No lo tienes: " + ", ".join(missing) + "."
    return line


def _keywords_line(items: list[CoverageItem]) -> str | None:
    kws = [i for i in items if i.kind == "keyword"]
    if not kws:
        return None
    seen = [i.requirement for i in kws if i.in_cv]
    absent = [i.requirement for i in kws if not i.in_cv]
    line = f"Palabras clave ATS en tu CV: {len(seen)}/{len(kws)}."
    if absent:
        line += " No aparecen (y no se añaden sin respaldo): " + ", ".join(absent) + "."
    return line


def _years(
    req: JobRequirements | None, tech_months: int
) -> tuple[dict[str, Any] | None, str | None]:
    if req is None or not req.min_years_experience:
        return None, None
    have = round(tech_months / 12, 1)
    ok = have >= req.min_years_experience
    years = {"required": req.min_years_experience, "have": have, "ok": ok}
    if ok:
        return years, None
    return years, (f"Piden {req.min_years_experience} año(s) de experiencia; tu experiencia "
                   f"técnica suma {have} (prácticas incluidas).")  # fmt: skip


def _languages(
    ctx: MatchContext, req: JobRequirements | None
) -> tuple[list[dict[str, Any]], list[str]]:
    langs: list[dict[str, Any]] = []
    lines: list[str] = []
    for sl in req.spoken_languages if req is not None else []:
        mine = ctx.languages.get(lang_code(sl.lang) or "", 0)
        need = lang_level(sl.level)
        ok = mine > 0 and (need == 0 or mine >= need)
        langs.append({"lang": sl.lang, "level": sl.level, "ok": ok})
        if not ok:
            what = "no consta en tu CV" if mine == 0 else "tu nivel es inferior al pedido"
            lines.append(f"Idioma {sl.lang}{f' ({sl.level})' if sl.level else ''}: {what}.")
    return langs, lines
