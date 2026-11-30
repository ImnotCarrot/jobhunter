"""Puntuación explicable (pipeline/match.py): funciones puras, sin BD ni LLM."""

import json
from pathlib import Path

import pytest

from jobhunter.config import Candidate, LanguageLevel, Locations, MatchingConfig, Search
from jobhunter.cv.aliases import TechAliases
from jobhunter.cv.facts import build_facts
from jobhunter.cv.schema import load_master_cv
from jobhunter.llm.bench import load_job_fixtures
from jobhunter.pipeline.match import (
    JobView,
    build_context,
    detect_language,
    detect_technologies,
    hard_filter,
    lang_code,
    lang_level,
    match_skill,
    rank_key,
    score_job,
)
from jobhunter.pipeline.requirements import JobRequirements

FIXTURES = Path(__file__).parent / "fixtures"
ALIASES = TechAliases.load()

SEARCH = Search(
    roles_include=["developer", "desarrollador"],
    roles_exclude_title=["senior", "lead", "manager"],
    max_years_required=1,
    locations=Locations(remote_countries=["ES"], onsite_cities=["Valencia", "Madrid"]),
    languages_ok=["es", "en"],
    min_salary_eur_year=20000,
    stack_preferred=["Python"],
    stack_avoid=["Odoo"],
)
CANDIDATE = Candidate(
    location="Valencia, España",
    languages=[LanguageLevel(lang="es", level="native"), LanguageLevel(lang="en", level="B2")],
)


def facts(**techs: bool) -> dict:
    """facts.json mínimo: nombre -> training_only."""
    return {"technologies": {k.replace("_", " "): {"training_only": v} for k, v in techs.items()},
            "languages": []}  # fmt: skip


@pytest.fixture
def ctx():
    f = facts(Python=False, Django=False, PostgreSQL=False, Git=False, React=True, Java=False,
              JavaScript=False)  # fmt: skip
    return build_context(SEARCH, MatchingConfig(), ALIASES, f, CANDIDATE)


@pytest.fixture
def example_ctx():
    cv = load_master_cv(FIXTURES / "master_cv.example.yaml", ALIASES)
    return build_context(SEARCH, MatchingConfig(), ALIASES, build_facts(cv, ALIASES), CANDIDATE)


def req(**kw) -> JobRequirements:
    base = {
        "title": "Junior Python Developer", "seniority": "junior", "min_years_experience": None,
        "must_have_skills": [], "nice_to_have_skills": [], "spoken_languages": [],
        "remote_type": "remote", "location": "España", "salary_min": None, "salary_max": None,
        "salary_currency": None, "offer_language": "es", "key_responsibilities": [],
        "ats_keywords": [], "noise": "none", "noise_reason": None,
    }  # fmt: skip
    base.update(kw)
    return JobRequirements.model_validate(base)


def job(**kw) -> JobView:
    base = {"id": 1, "title": "Desarrollador Python Junior", "company": "Acme",
            "location": "Valencia", "remote_type": "remote", "seniority": "junior",
            "description": "Buscamos un desarrollador junior para el equipo de backend. " * 10}
    base.update(kw)
    return JobView(**base)


# --------------------------------------------------------------------------- skills


@pytest.mark.parametrize(
    ("requirement", "status", "via"),
    [
        ("Python", "have", "Python"),
        ("Postgres", "have", "PostgreSQL"),  # alias
        ("Python 3.12", "have", "Python"),  # versión
        ("Django (DRF)", "have", "Django"),  # paréntesis
        ("Java o Kotlin", "have", "Java"),  # alternativas
        ("React", "training", "React"),  # solo formación
        ("MySQL", "related", "PostgreSQL"),  # misma familia
        ("Bases de datos relacionales", "have", "PostgreSQL"),  # requisito genérico
        ("control de versiones", "have", "Git"),
        ("Kotlin", "related", "Java"),
        ("Ruby", "missing", None),  # OOP no hace "parecidos" a todos los lenguajes
        ("AWS", "missing", None),
        ("modern Javascript", "have", "JavaScript"),  # tecnología dentro del texto
        ("experience with React", "training", "React"),
        ("data structures and algorithms", "have", "Java"),  # fundamentos
        ("Programming", "have", "Java"),
        ("GitHub Actions", "missing", None),  # no es "control de versiones"
        ("platform engineering", "missing", None),
    ],
)
def test_match_skill(ctx, requirement, status, via) -> None:
    m = match_skill(ctx, requirement)
    assert (m.status, m.via) == (status, via)


def test_skills_text_is_readable(ctx) -> None:
    r = req(must_have_skills=["Python", "Django", "Docker", "AWS", "React", "PostgreSQL"],
            nice_to_have_skills=["Kubernetes", "Git"])  # fmt: skip
    res = score_job(ctx, job(), r)
    text = res.components["skills"].text
    assert "Cubres 3/6 must-have" in text
    assert "parcial: React (formación)" in text
    assert "te falta: Docker, AWS" in text
    assert "Cubres 1/2 nice-to-have; te falta: Kubernetes" in text
    assert "stack preferido (Python)" in text
    bd = res.breakdown(MatchingConfig().weights.model_dump())
    assert bd["must_have"]["missing"] == ["Docker", "AWS"]
    assert bd["must_have"]["training"] == ["React (formación)"]
    assert res.short.startswith("3/6 must, falta Docker, AWS")


def test_skill_credits_and_share(ctx) -> None:
    m = MatchingConfig()
    # 1 de 2 must (0.5) y 1 de 1 nice (1.0) -> 0.75*0.5 + 0.25*1 = 0.625 (+0.05 stack preferido)
    res = score_job(ctx, job(), req(must_have_skills=["Python", "AWS"],
                                    nice_to_have_skills=["Git"]))  # fmt: skip
    assert res.components["skills"].value == pytest.approx(m.must_have_share * 0.5 + 0.25 + 0.05)
    res = score_job(ctx, job(), req(must_have_skills=["React"]))
    assert res.components["skills"].value == pytest.approx(m.training_credit)


# --------------------------------------------------------------------------- filtros duros


@pytest.mark.parametrize(
    ("kw", "r", "fragment"),
    [
        ({"is_active": False}, None, "inactiva"),
        ({"is_duplicate": True}, None, "duplicada"),
        ({"is_relevant": False, "relevance_reason": "fuera de España"}, None, "fuera de perfil"),
        ({"title": "Senior Python Developer"}, None, "«senior»"),
        ({"seniority": "senior", "title": "Python Developer"}, None, "seniority senior"),
        ({"seniority": "unknown", "title": "Python Developer"}, {"seniority": "senior"},
         "seniority senior"),
        ({"description": "Wir suchen einen Entwickler mit Erfahrung in der Softwareentwicklung "
                         "und die Arbeit ist für uns sehr wichtig, und wir sind ein Team. " * 6},
         None, "alemán"),
        ({"remote_type": "unknown"}, {"remote_type": "onsite"}, "work_modes_ok"),
    ],
)  # fmt: skip
def test_hard_filters(ctx, kw, r, fragment) -> None:
    c = ctx
    if r and r.get("remote_type") == "onsite":
        c = build_context(SEARCH.model_copy(update={"work_modes_ok": ["remote", "hybrid"]}),
                          MatchingConfig(), ALIASES, facts(Python=False), CANDIDATE)  # fmt: skip
    reasons = hard_filter(c, job(**kw), req(**r) if r else None)
    assert any(fragment in x for x in reasons), reasons
    res = score_job(c, job(**kw), req(**r) if r else None)
    assert res.score is None and not res.passed


def test_passes_hard_filter(ctx) -> None:
    assert hard_filter(ctx, job(), req()) == []
    # Las reglas mandan sobre el LLM si no son unknown.
    assert hard_filter(ctx, job(seniority="junior"), req(seniority="senior")) == []


# --------------------------------------------------------------------------- componentes


def test_seniority_years(ctx) -> None:
    assert score_job(ctx, job(), req()).components["seniority"].value == 1.0
    assert score_job(ctx, job(), req(min_years_experience=2)).components["seniority"].value == 0.6
    assert score_job(ctx, job(), req(min_years_experience=3)).components["seniority"].value == 0.35
    mid = score_job(ctx, job(seniority="mid"), req()).components["seniority"]
    assert mid.value == 0.3 and "mid" in mid.text
    unk = score_job(ctx, job(seniority="unknown"), req(seniority="junior"))
    assert unk.effective_seniority == "junior"
    assert "análisis LLM" in unk.components["seniority"].text


def test_location(ctx) -> None:
    def loc(**kw):
        return score_job(ctx, job(**kw), req(remote_type="unknown")).components["location"]

    assert loc(remote_type="remote").value == 1.0
    assert loc(remote_type="hybrid", location="Valencia, Spain").value == 1.0
    other = loc(remote_type="hybrid", location="Madrid")
    assert other.value == 0.75 and "fuera de tu ciudad" in other.text
    assert loc(remote_type="onsite", location="Madrid").value == 0.6
    assert loc(remote_type="unknown", location="Sevilla").value == 0.5
    # La fuente dice "Spain" y el análisis concreta la ciudad.
    both = score_job(ctx, job(remote_type="unknown", location="Spain"),
                     req(remote_type="onsite", location="Madrid, Spain")).components["location"]
    assert both.value == 0.6 and "Madrid" in both.text


def test_stack_preferred_only_when_requested(ctx) -> None:
    asked = score_job(ctx, job(), req(must_have_skills=["Python 3"])).components["skills"]
    assert "stack preferido (Python)" in asked.text
    generic = score_job(ctx, job(), req(must_have_skills=["algorithms"])).components["skills"]
    assert "stack preferido" not in generic.text


def test_language(ctx) -> None:
    def lang(**kw):
        return score_job(ctx, job(), req(**kw)).components["language"]

    assert lang(spoken_languages=[{"lang": "Inglés", "level": "B2"}]).value == 1.0
    assert lang(spoken_languages=[{"lang": "English", "level": "C1"}]).value == 0.5
    de = lang(spoken_languages=[{"lang": "German", "level": "fluent"}])
    assert de.value == 0.0 and "alemán" in de.text
    ca = lang(spoken_languages=[{"lang": "Catalán", "level": "valorable"}])
    assert ca.value == 0.7


def test_lang_helpers() -> None:
    assert lang_code("Castellano") == "es" and lang_code("English") == "en"
    assert lang_code("Klingon") is None
    assert lang_level("Nativo") > lang_level("C1") > lang_level("B2") > lang_level("básico")


def test_salary(ctx) -> None:
    s = score_job(ctx, job(), req(salary_min=22000, salary_max=26000, salary_currency="EUR"))
    assert s.components["salary"].value == 1.0
    low = score_job(ctx, job(), req(salary_min=15000, salary_max=16000, salary_currency="EUR"))
    assert low.components["salary"].value == pytest.approx(0.8)
    assert score_job(ctx, job(), req()).components["salary"].value is None


def test_missing_components_do_not_count(ctx) -> None:
    """Sin salario ni embeddings, la puntuación es la media ponderada del resto."""
    res = score_job(ctx, job(), req(must_have_skills=["Python"]))
    assert res.components["salary"].value is None
    assert res.components["embedding"].value is None
    bd = res.breakdown(MatchingConfig().weights.model_dump())
    assert set(bd["missing_components"]) == {"salary", "embedding"}
    assert res.score == 100.0  # todo lo disponible es perfecto


def test_embedding_scale(ctx) -> None:
    m = MatchingConfig()
    assert score_job(ctx, job(), req(), 0.2).components["embedding"].value == 0.0
    mid = (m.embedding_floor + m.embedding_ceil) / 2
    assert score_job(ctx, job(), req(), mid).components["embedding"].value == pytest.approx(0.5)
    assert score_job(ctx, job(), req(), 0.9).components["embedding"].value == 1.0


def test_multipliers(ctx) -> None:
    base = score_job(ctx, job(), req(must_have_skills=["Python"])).score
    spam = score_job(ctx, job(), req(must_have_skills=["Python"], noise="spam",
                                     noise_reason="pide pagar un curso"))  # fmt: skip
    assert spam.score == pytest.approx(base * MatchingConfig().noise_spam_factor)
    assert "pide pagar un curso" in spam.multipliers[0][1]
    odoo = score_job(ctx, job(), req(must_have_skills=["Python", "Odoo"]))
    assert any("Odoo" in r for _, r in odoo.multipliers)


# --------------------------------------------------------------------------- sin LLM


def test_detect_technologies_and_language() -> None:
    fx = {j.id: j for j in load_job_fixtures(FIXTURES / "jobs")}
    techs = detect_technologies(ALIASES, fx["01_es_junior_backend_remote"].text)
    assert {"Python", "Django", "PostgreSQL", "Git", "Docker", "pytest"} <= set(techs)
    assert "Go" not in detect_technologies(ALIASES, "Go to our website and rest a bit. " * 3)
    assert "Java" not in detect_technologies(ALIASES, "Sabes JavaScript")
    assert detect_language(fx["01_es_junior_backend_remote"].text) == "es"
    assert detect_language(fx["04_en_mid_fullstack_remote"].text) == "en"
    assert detect_language("hola") is None


def test_score_without_requirements_uses_rules(example_ctx) -> None:
    fx = {j.id: j for j in load_job_fixtures(FIXTURES / "jobs")}
    res = score_job(example_ctx, job(description=fx["01_es_junior_backend_remote"].text))
    assert res.passed and not res.analyzed
    assert "sin análisis LLM" in res.components["skills"].text
    assert "sin analizar" in res.short


# --------------------------------------------------------------------------- determinismo


def test_score_is_deterministic(example_ctx) -> None:
    fx = load_job_fixtures(FIXTURES / "jobs")
    r = req(must_have_skills=["Python", "Django", "AWS", "React"],
            nice_to_have_skills=["Docker", "Kubernetes"],
            spoken_languages=[{"lang": "Inglés", "level": "B2"}],
            salary_min=24000, salary_currency="EUR", min_years_experience=1)  # fmt: skip
    w = MatchingConfig().weights.model_dump()
    first = [score_job(example_ctx, job(id=i, description=f.text), r, 0.51)
             for i, f in enumerate(fx)]  # fmt: skip
    # Contexto reconstruido desde cero y orden inverso: mismo resultado exacto.
    cv = load_master_cv(FIXTURES / "master_cv.example.yaml", ALIASES)
    ctx2 = build_context(SEARCH, MatchingConfig(), TechAliases.load(),
                         build_facts(cv, ALIASES), CANDIDATE)  # fmt: skip
    second = [score_job(ctx2, job(id=i, description=f.text), r, 0.51)
              for i, f in reversed(list(enumerate(fx)))][::-1]  # fmt: skip
    for a, b in zip(first, second, strict=True):
        assert a.score == b.score
        assert json.dumps(a.breakdown(w), sort_keys=True) == json.dumps(b.breakdown(w),
                                                                         sort_keys=True)


def test_ranking_order(example_ctx) -> None:
    good = score_job(example_ctx, job(id=2),
                     req(must_have_skills=["Python", "Django", "PostgreSQL"]), 0.6)  # fmt: skip
    meh = score_job(example_ctx, job(id=1, seniority="mid", title="Desarrollador .NET"),
                    req(must_have_skills=["C#", ".NET", "Azure"], min_years_experience=3),
                    0.4)  # fmt: skip
    tie = score_job(example_ctx, job(id=3),
                    req(must_have_skills=["Python", "Django", "PostgreSQL"]), 0.6)  # fmt: skip
    ordered = sorted([meh, tie, good], key=rank_key)
    assert [r.job_id for r in ordered] == [2, 3, 1]
    assert good.score > 80 > 40 > meh.score
