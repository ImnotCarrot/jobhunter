"""`jobhunter cv facts`: data/facts.json, entidades permitidas derivadas del CV maestro.

Es la referencia del validador anti-invención (Fase 5): todo lo que aparezca en un CV o carta
generados debe estar aquí. Determinista y regenerable (salvo `generated_at`).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jobhunter.cv.aliases import TechAliases, get_aliases
from jobhunter.cv.schema import CVError, MasterCV
from jobhunter.cv.validate_master import validate_master

FACTS_VERSION = 1
# 40 %, 3,5, 1.200, 6, 2025… (cifras con decimales/miles y porcentaje opcional)
_NUMBER_RE = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*(?:\s?%)?(?![\w])")


def extract_numbers(text: str) -> list[str]:
    return [m.group(0).replace(" ", "") for m in _NUMBER_RE.finditer(text)]


def _uniq(values: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for v in values:
        v = v.strip()
        if v and v.lower() not in seen:
            seen[v.lower()] = v
    return sorted(seen.values(), key=str.lower)


def build_facts(cv: MasterCV, aliases: TechAliases, source_sha256: str = "") -> dict[str, Any]:
    used = cv.used_tech()
    tech_names = _uniq([*used, *cv.skill_names()])
    training = {i.name.lower() for g in cv.skills for i in g.items if i.is_training}
    technologies = {
        t: {
            "aliases": sorted(aliases.aliases_for(t), key=str.lower),
            "evidence": sorted(set(used.get(t, []))),
            "in_skills": t.lower() in {s.lower() for s in cv.skill_names()},
            "training_only": t.lower() in training and not used.get(t),
        }
        for t in tech_names
    }
    numbers = []
    for path, id_, text in cv.iter_texts():
        for n in extract_numbers(text):
            numbers.append({"value": n, "source_id": id_, "path": path})

    dates: dict[str, dict[str, Any]] = {}
    for x in [*cv.education, *cv.experience, *cv.projects]:
        if x.start or x.end:
            dates[x.id] = {"start": x.start, "end": x.end}
        if getattr(x, "periods", None):
            dates[x.id]["periods"] = [{"start": p.start, "end": p.end} for p in x.periods]
    for c in cv.certifications:
        if c.date:
            dates[c.id] = {"start": c.date, "end": c.date}

    return {
        "version": FACTS_VERSION,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_sha256": source_sha256,
        "technologies": technologies,
        "companies": _uniq([x.company for x in cv.experience]),
        "roles": _uniq([x.role for x in cv.experience]),
        "institutions": _uniq([e.institution for e in cv.education]),
        "degrees": _uniq([e.degree for e in cv.education]),
        "projects": _uniq([p.name for p in cv.projects]),
        "dates": dates,
        "numbers": numbers,
        "languages": [{"lang": la.lang, "level": la.level} for la in cv.languages],
        "certifications": [
            {"id": c.id, "name": c.name, "issuer": c.issuer, "date": c.date}
            for c in cv.certifications
        ],
        "ids": sorted(cv.all_ids()),
    }


def generate_facts(
    master_yaml: Path, out_path: Path, aliases: TechAliases | None = None
) -> tuple[dict[str, Any], list[str]]:
    """Valida el CV maestro y escribe facts.json. Devuelve (facts, avisos)."""
    aliases = aliases or get_aliases()
    report = validate_master(master_yaml, aliases)
    if not report.ok or report.cv is None:
        details = "; ".join(str(e) for e in report.errors[:5])
        raise CVError(f"El CV maestro tiene errores; corrígelos antes de generar facts: {details}")
    sha = hashlib.sha256(master_yaml.read_bytes()).hexdigest()
    facts = build_facts(report.cv, aliases, sha)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")
    notes = []
    if report.review_lines:
        notes.append(f"quedan {len(report.review_lines)} marca(s) # REVISAR en el CV maestro")
    return facts, notes
