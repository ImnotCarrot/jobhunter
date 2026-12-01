"""Validador anti-invención (cv/validate.py): tests adversariales y casos que deben pasar."""

import pytest
from conftest import load_example_cv

from jobhunter.cv.tailored import base_from_master
from jobhunter.cv.validate import CVValidator, Limits

B1 = "exp_fct_b1"  # "Desarrollé 6 endpoints REST con Django REST Framework para el módulo…"
B2 = "exp_fct_b2"  # "Escribí tests con pytest que elevaron la cobertura … del 40 % al 70 %."
B3 = "exp_fct_b3"  # "Maqueté 4 pantallas del panel de administración en React a partir de … Figma."


@pytest.fixture
def v(example_cv, aliases):
    cv, facts = example_cv
    return CVValidator(cv, facts, aliases, Limits(bullet_max_chars=220, summary_max_chars=450))


def _text(cv, bid):
    return next(b.text for _, _, b in cv.iter_bullets() if b.id == bid)


def rules(violations, severity="error"):
    return {x.rule for x in violations if x.severity == severity}


# --------------------------------------------------------------------------- deben pasar


def test_master_cv_validates_itself(v, example_cv) -> None:
    cv, _ = example_cv
    rep = v.check_tailored(base_from_master(cv, 1, "es", "light"))
    assert rep.ok and not rep.violations


def test_every_original_text_passes_its_scope(v, example_cv) -> None:
    cv, _ = example_cv
    for _, _, b in cv.iter_bullets():
        assert not v.check_text(b.text, v.bullet_scope(b.id)), b.id
    s = cv.summary_variants[0].text
    assert not rules(v.check_text(s, v.scope("summary", s)))


def test_reordering_bullets_is_fine(v, example_cv) -> None:
    cv, _ = example_cv
    t = base_from_master(cv, 1, "es", "light")
    t.experience[0].bullets.reverse()
    t.skills.reverse()
    t.section_order = ["summary", "projects", "experience", "skills", "education", "languages"]
    assert v.check_tailored(t).ok


def test_faithful_rewrite_and_aliases_pass(v, example_cv) -> None:
    cv, _ = example_cv
    text = "Maqueté 4 pantallas del panel de administración con React y JS a partir de Figma."
    assert not rules(v.check_text(text, v.bullet_scope(B3)))


def test_faithful_translation_keeps_numbers(v) -> None:
    text = "Wrote tests with pytest that raised the orders module coverage from 40% to 70%."
    assert not rules(v.check_text(text, v.bullet_scope(B2, translated=True)))
    # "8,59" ↔ "8.59" es la misma cifra
    sc = v.scope("detail", "Nota media: 9,5", translated=True)
    assert not rules(v.check_text("Average grade: 9.5", sc))


# --------------------------------------------------------------------------- adversariales


def test_rejects_technology_not_in_the_bullet(v, example_cv) -> None:
    cv, _ = example_cv
    bad = _text(cv, B1).replace("Django REST Framework", "Django REST Framework y Docker")
    vs = v.check_text(bad, v.bullet_scope(B1))
    assert "tech" in rules(vs) and any("Docker" in x.reason for x in vs)


def test_rejects_technology_not_in_the_cv(v, example_cv) -> None:
    cv, _ = example_cv
    summary = cv.summary_variants[0].text + " Experiencia con Kubernetes y GraphQL."
    vs = v.check_text(summary, v.scope("summary", cv.summary_variants[0].text))
    reasons = " ".join(x.reason for x in vs)
    assert "tech" in rules(vs) and "Kubernetes" in reasons and "GraphQL" in reasons


@pytest.mark.parametrize("term", ["QuarkDB2", "NeoFlowJS", "Terraformix"])
def test_rejects_unknown_invented_technology(v, example_cv, term) -> None:
    cv, _ = example_cv
    bad = _text(cv, B1).replace("REST con", f"REST con {term} y")
    assert rules(v.check_text(bad, v.bullet_scope(B1))) & {"unknown_term", "proper_noun"}


def test_rejects_invented_number(v, example_cv) -> None:
    cv, _ = example_cv
    bad = _text(cv, B1).replace("6 endpoints", "8 endpoints")
    assert "number" in rules(v.check_text(bad, v.bullet_scope(B1)))
    bad = _text(cv, B2) + " Mejoré el rendimiento un 35 %."
    assert "number" in rules(v.check_text(bad, v.bullet_scope(B2)))
    bad = _text(cv, B1).replace("6 endpoints", "cientos de endpoints")
    assert "number" in rules(v.check_text(bad, v.bullet_scope(B1)))


def test_rejects_years_of_experience_not_supported_by_dates(v, example_cv) -> None:
    cv, _ = example_cv
    base = cv.summary_variants[0].text
    for claim in ("Con 3 años de experiencia en backend.", "Two years of experience with Django."):
        vs = v.check_text(f"{base} {claim}", v.scope("summary", base))
        assert "years_claim" in rules(vs), claim


def test_rejects_inflated_role_and_seniority(v, example_cv) -> None:
    cv, _ = example_cv
    base = cv.summary_variants[0].text
    for claim in ("Desarrolladora senior.", "Lideré el equipo de backend.",
                  "Proficient in Django.", "Responsable de la arquitectura."):  # fmt: skip
        vs = v.check_text(f"{base} {claim}", v.scope("summary", base))
        assert "role_inflation" in rules(vs), claim


def test_rejects_changed_role_company_dates_in_snapshot(v, example_cv) -> None:
    cv, _ = example_cv
    cases = {
        "role": lambda t: setattr(t.experience[0], "role", "Ingeniera de software"),
        "company": lambda t: setattr(t.experience[0], "company", "Google"),
        "end": lambda t: setattr(t.experience[0], "end", "2025-12"),
        "start": lambda t: setattr(t.education[0], "start", "2021-09"),
        "institution": lambda t: setattr(t.education[0], "institution", "MIT"),
        "degree": lambda t: setattr(t.education[0], "degree", "Grado en Informática"),
        "project": lambda t: setattr(t.projects[0], "tech", [*t.projects[0].tech, "AWS"]),
        "skill": lambda t: t.skills[0].items.append(t.skills[0].items[0].model_copy(
            update={"name": "Rust"})),
        "email": lambda t: setattr(t.basics, "email", "otra@example.com"),
    }  # fmt: skip
    for name, mutate in cases.items():
        t = base_from_master(cv, 1, "es", "light")
        mutate(t)
        rep = v.check_tailored(t)
        assert not rep.ok and "entity" in rules(rep.violations), name


def test_rejects_tampered_original_and_unknown_bullet(v, example_cv) -> None:
    cv, _ = example_cv
    t = base_from_master(cv, 1, "es", "light")
    t.experience[0].bullets[0].original = "Lideré un equipo de 10 personas."
    t.experience[0].bullets[0].text = "Lideré un equipo de 10 personas."
    assert not v.check_tailored(t).ok
    t = base_from_master(cv, 1, "es", "light")
    t.experience[0].bullets.append(t.projects[0].bullets[0])  # bullet de otra entrada
    assert not v.check_tailored(t).ok


def test_rejects_date_in_text(v, example_cv) -> None:
    cv, _ = example_cv
    bad = _text(cv, B1) + " Trabajo en Django desde 2019."
    assert "number" in rules(v.check_text(bad, v.bullet_scope(B1)))


def test_rejects_placeholders_and_length(v, example_cv) -> None:
    cv, _ = example_cv
    for bad in ("Desarrollé APIs para [EMPRESA].", "Desarrollé {{ tech }}.", "TODO: completar"):
        assert "placeholder" in rules(v.check_text(bad, v.bullet_scope(B1))), bad
    long = _text(cv, B1) + " " + "Con Django REST Framework. " * 10
    assert "length" in rules(v.check_text(long, v.bullet_scope(B1)))
    s = cv.summary_variants[0].text
    assert "length" in rules(v.check_text(s * 4, v.scope("summary", s)))


def test_training_skill_presented_as_experience(aliases) -> None:
    def mutate(d):
        d["skills"][0]["items"].append({"name": "TypeScript", "level": "formación"})

    cv, facts = load_example_cv(aliases, mutate)
    v = CVValidator(cv, facts, aliases)
    s = cv.summary_variants[0].text
    vs = v.check_text(s + " Experiencia profesional con TypeScript.", v.scope("summary", s))
    assert "tech" in rules(vs)
    ok = v.check_text(s + " Con formación en TypeScript.", v.scope("summary", s))
    assert "tech" not in rules(ok)
    # en un bullet nunca: no está en el original
    bad = _text(cv, B3) + " También con TypeScript."
    assert "tech" in rules(v.check_text(bad, v.bullet_scope(B3)))


def test_rejects_offer_terms_phrases_and_names(example_cv, aliases) -> None:
    cv, facts = example_cv
    job = ("Buscamos alguien con data engineering y clean code. Trabajarás con Hydra, nuestra "
           "plataforma interna, y con el equipo de Barcelona.")  # fmt: skip
    v = CVValidator(cv, facts, aliases, job_text=job, offer_terms=["data engineering", "Python"])
    s = cv.summary_variants[0].text
    # "Python" sí está en el CV: no es un término que falte
    assert v.offer_terms == ["data engineering"]
    vs = v.check_text(s + " Experiencia en data engineering.", v.scope("summary", s))
    assert "offer_term" in rules(vs)
    bad = _text(cv, B1) + " Aplicando clean code."
    assert "offer_phrase" in rules(v.check_text(bad, v.bullet_scope(B1)))
    bad = _text(cv, B1).replace("tienda online", "tienda online sobre Hydra")
    vs = v.check_text(bad, v.bullet_scope(B1))
    assert "proper_noun" in rules(vs)
    # Barcelona tampoco está en el CV; ni en una traducción se acepta lo que viene de la oferta
    bad = "Built 6 REST endpoints with Django REST Framework for an online shop in Hydra."
    assert "proper_noun" in rules(v.check_text(bad, v.bullet_scope(B1, translated=True)))


def test_rejects_padding_in_same_language_rewrite(v, example_cv) -> None:
    cv, _ = example_cv
    bad = _text(cv, B1).rstrip(".") + " para resolver problemas reales de negocio."
    assert "novel_words" in rules(v.check_text(bad, v.bullet_scope(B1)))
    # un cambio de forma verbal no cuenta como contenido nuevo
    ok = _text(cv, B1).replace("Desarrollé", "Desarrollo de")
    assert "novel_words" not in rules(v.check_text(ok, v.bullet_scope(B1)))


def test_report_shape(v, example_cv) -> None:
    cv, _ = example_cv
    t = base_from_master(cv, 1, "es", "light")
    t.experience[0].role = "CTO"
    d = v.check_tailored(t).as_dict()
    assert d["ok"] is False and d["errors"][0]["rule"] == "entity" and d["warnings"] == []
