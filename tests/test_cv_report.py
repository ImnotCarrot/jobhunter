"""Cobertura honesta (cv/coverage.py) y diff legible (cv/diff.py)."""

from jobhunter.config import MatchingConfig, Search
from jobhunter.cv.coverage import build_coverage
from jobhunter.cv.diff import build_diff
from jobhunter.cv.tailored import Omitted, base_from_master
from jobhunter.pipeline.match import build_context
from jobhunter.pipeline.requirements import JobRequirements, SpokenLanguage


def _req(**kw) -> JobRequirements:
    base = dict(
        title="Junior", seniority="junior", must_have_skills=["Python", "Kubernetes", "testing"],
        nice_to_have_skills=["TypeScript", "MySQL"], remote_type="remote", offer_language="en",
        ats_keywords=["Django", "data engineering"], min_years_experience=2,
        spoken_languages=[SpokenLanguage(lang="English", level="C1"),
                          SpokenLanguage(lang="German", level=None)],
    )  # fmt: skip
    base.update(kw)
    return JobRequirements(**base)


def test_coverage_tells_the_truth(example_cv, aliases) -> None:
    cv, facts = example_cv
    ctx = build_context(Search(), MatchingConfig(), aliases, facts)
    t = base_from_master(cv, 1, "es", "light")
    master_text = "\n".join(x for _, _, x in cv.iter_texts())
    cov = build_coverage(ctx, _req(), t, tech_months=4, master_text=master_text)
    by = {i["requirement"]: i for i in cov["items"]}
    assert by["Python"]["status"] == "have" and by["Python"]["in_cv"]
    assert by["Kubernetes"]["status"] == "missing" and not by["Kubernetes"]["in_cv"]
    assert by["testing"]["status"] == "mentioned"  # "Escribí tests con pytest…"
    assert by["MySQL"]["status"] == "related"  # tienes PostgreSQL/SQLite
    assert by["data engineering"]["in_cv"] is False
    text = "\n".join(cov["summary"])
    assert "No lo tienes: Kubernetes" in text
    assert "Piden 2 año(s)" in text and "0.3" in text
    assert "German" in text and "no consta" in text
    assert "data engineering" in text and "no se añaden" in text
    assert cov["years"] == {"required": 2, "have": 0.3, "ok": False}


def test_coverage_without_analysis_uses_detected_tech(example_cv, aliases) -> None:
    cv, facts = example_cv
    ctx = build_context(Search(), MatchingConfig(), aliases, facts)
    t = base_from_master(cv, 1, "es", "light")
    cov = build_coverage(ctx, None, t, job_text="Buscamos Python y Go con Kubernetes")
    assert cov["analyzed"] is False
    assert {i["requirement"] for i in cov["items"]} >= {"Python", "Kubernetes"}


def test_diff_lists_changes(example_cv) -> None:
    cv, _ = example_cv
    t = base_from_master(cv, 7, "es", "full")
    t.summary.text, t.summary.status = "Resumen adaptado.", "rewritten"
    bl = t.experience[0].bullets
    bl[0], bl[1] = bl[1], bl[0]
    bl[0].text, bl[0].status = "Texto reformulado.", "rewritten"
    bl[2].status = "fallback"
    t.skills[0].items[0].highlighted = True
    t.section_order = ["summary", "skills", "projects", "experience", "education", "languages",
                       "certifications"]  # fmt: skip
    t.omitted.append(Omitted(id="prj_gastos_b1", kind="bullet", reason="espacio"))
    md = build_diff(cv, t, {"title": "Junior Dev", "company": "Acme"})
    assert "# Cambios del CV adaptado · oferta #7" in md and "Junior Dev" in md
    assert "Proyectos → Experiencia laboral" in md
    assert "+ ahora: Resumen adaptado." in md
    assert "`exp_fct_b2`: posición 2 → 1 (reformulado)" in md
    assert "+ ahora: Texto reformulado." in md
    assert "no pasó la validación" in md
    assert "destacadas (las pide la oferta): Python" in md
    assert "bullet `prj_gastos_b1`: espacio" in md


def test_diff_without_changes(example_cv) -> None:
    cv, _ = example_cv
    md = build_diff(cv, base_from_master(cv, 1, "es", "light"))
    assert md.count("sin cambios") >= 3 and "- nada" in md
