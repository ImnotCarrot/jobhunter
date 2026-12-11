"""Análisis con LLM (FakeLLMClient), ranking y feedback sobre SQLite en memoria."""

import re
from pathlib import Path

import pytest
from conftest import load_job_fixtures
from sqlalchemy import select

from jobhunter.config import Candidate, LanguageLevel, Locations, MatchingConfig, Search
from jobhunter.cv.aliases import TechAliases
from jobhunter.cv.facts import build_facts
from jobhunter.cv.schema import load_master_cv
from jobhunter.db.models import Job, RemoteType, Seniority, UserFeedback
from jobhunter.llm.errors import OllamaUnavailableError
from jobhunter.llm.fake import FakeLLMClient
from jobhunter.pipeline.analyze import analyze_jobs, is_fresh, load_requirements, prompt_version
from jobhunter.pipeline.match import build_context
from jobhunter.pipeline.requirements import TASK
from jobhunter.services.ranking import rank_jobs, rate_job

FIXTURES = Path(__file__).parent / "fixtures"
ALIASES = TechAliases.load()
CV = load_master_cv(FIXTURES / "master_cv.example.yaml", ALIASES)
SEARCH = Search(
    roles_exclude_title=["senior", "lead"],
    locations=Locations(remote_countries=["ES"], onsite_cities=["Valencia"]),
    languages_ok=["es", "en"],
)
CANDIDATE = Candidate(location="Valencia", languages=[LanguageLevel(lang="en", level="B2")])
FX = {f.id: f for f in load_job_fixtures(FIXTURES / "jobs")}


def _title_of(fx) -> str:
    """'05_es_senior_java_onsite' -> 'Senior Java Developer #05' (único y con el nivel)."""
    num, _, level, area, *_ = fx.id.split("_")
    return f"{level.title()} {area.title()} Developer #{num}"


def _requirements_for(fx) -> dict:
    e = fx.expected
    years = e["min_years"][-1] if isinstance(e["min_years"], list) else e["min_years"]
    return {
        "title": _title_of(fx), "seniority": e["seniority"], "min_years_experience": years,
        "must_have_skills": e["must_skills"], "nice_to_have_skills": [],
        "spoken_languages": [], "remote_type": e["remote_type"], "location": "Valencia",
        "salary_min": None, "salary_max": None, "salary_currency": None,
        "offer_language": e["offer_language"], "key_responsibilities": [],
        "ats_keywords": e["must_skills"], "noise": "generic" if fx.noise else "none",
        "noise_reason": "plantilla genérica" if fx.noise else None,
    }  # fmt: skip


def fake_llm(fail: set[str] | None = None) -> FakeLLMClient:
    """Responde según la oferta que aparezca en el prompt (por su título)."""
    by_title = {_title_of(f): f for f in FX.values()}

    def respond(system: str, user: str) -> dict:
        title = next(t for t in by_title if t in user)
        if fail and by_title[title].id in fail:
            return {"title": "incompleta"}  # no valida -> StructuredOutputError
        return _requirements_for(by_title[title])

    return FakeLLMClient(responses={TASK: respond})


@pytest.fixture
def ctx():
    return build_context(SEARCH, MatchingConfig(top_n_for_llm_analysis=50), ALIASES,
                         build_facts(CV, ALIASES), CANDIDATE)  # fmt: skip


@pytest.fixture
def sf(sqlite_sessionmaker):
    with sqlite_sessionmaker() as s:
        for i, fx in enumerate(sorted(FX.values(), key=lambda f: f.id), 1):
            e = fx.expected
            s.add(Job(
                id=i, source="manual", external_id=fx.id, url=f"https://x/{i}",
                title=_title_of(fx), company="Acme", location="Valencia",
                remote_type=RemoteType(e["remote_type"]), description_text=fx.text,
                # Las reglas no siempre aciertan: la mitad quedan unknown para el LLM.
                seniority=Seniority(e["seniority"]) if i % 2 else Seniority.UNKNOWN,
                content_hash=f"h{i}", is_relevant=True,
            ))  # fmt: skip
        s.commit()
    return sqlite_sessionmaker


def _count_llm(fake: FakeLLMClient, kind: str = "structured") -> int:
    return sum(c.kind == kind for c in fake.calls)


# --------------------------------------------------------------------------- análisis


def test_analyze_only_hard_filter_passing_and_cached(sf, ctx) -> None:
    fake = fake_llm()
    rep = analyze_jobs(sf, fake, ctx)
    with sf() as s:
        jobs = {j.external_id: j for j in s.scalars(select(Job))}
        # Títulos "Senior …" no pasan el filtro duro: no se envían al LLM.
        senior = [j for j in jobs.values() if re.search(r"(?i)\bsenior\b", j.title)]
        assert senior and all(j.requirements is None for j in senior)
        analyzed = [j for j in jobs.values() if j.requirements is not None]
        assert len(analyzed) == rep.analyzed == rep.selected == _count_llm(fake)
        j = analyzed[0]
        assert load_requirements(j) is not None
        assert j.analysis_meta["model"] == "fake-model"
        assert j.analysis_meta["prompt_version"] == prompt_version()
        assert is_fresh(j, "fake-model", prompt_version())
    # Segunda pasada: nada que hacer.
    rep2 = analyze_jobs(sf, fake, ctx)
    assert rep2.analyzed == 0 and rep2.fresh == rep.analyzed
    assert _count_llm(fake) == rep.analyzed
    # Si cambia el contenido de una oferta, se reanaliza solo esa.
    with sf() as s:
        s.get(Job, analyzed[0].id).content_hash = "cambiado"
        s.commit()
    assert analyze_jobs(sf, fake, ctx).analyzed == 1
    # --force reanaliza todas las candidatas.
    assert analyze_jobs(sf, fake, ctx, force=True).analyzed == rep.analyzed


def test_analyze_respects_top_n_and_prescore(sf, ctx) -> None:
    fake = fake_llm()
    rep = analyze_jobs(sf, fake, ctx, limit=2)
    assert rep.analyzed == 2 and rep.remaining == rep.candidates - 2
    with sf() as s:
        done = [j.external_id for j in s.scalars(select(Job).where(Job.requirements.is_not(None)))]
    # Las dos con más encaje previo (Python/Django junior) van primero, no las primeras por id.
    assert "01_es_junior_backend_remote" in done


def test_analyze_errors_do_not_stop_the_rest(sf, ctx) -> None:
    fake = fake_llm(fail={"01_es_junior_backend_remote"})
    rep = analyze_jobs(sf, fake, ctx)
    assert len(rep.errors) == 1 and rep.analyzed == rep.selected - 1


def test_analyze_aborts_when_ollama_is_down(sf, ctx) -> None:
    fake = FakeLLMClient(responses={TASK: lambda s, u: (_ for _ in ()).throw(
        OllamaUnavailableError("http://localhost:11434"))})  # fmt: skip
    with pytest.raises(OllamaUnavailableError):
        analyze_jobs(sf, fake, ctx)


def test_analyze_explicit_ids_and_llm_seniority(sf, ctx) -> None:
    fake = fake_llm()
    with sf() as s:
        senior_id = s.scalars(select(Job.id).where(Job.title.ilike("%senior%"))).first()
    rep = analyze_jobs(sf, fake, ctx, job_ids=[senior_id])
    assert rep.analyzed == 1  # explícita: se analiza aunque no pase el filtro duro


# --------------------------------------------------------------------------- ranking


def test_rank_stores_scores_and_is_deterministic(sf, ctx) -> None:
    fake = fake_llm()
    analyze_jobs(sf, fake, ctx)
    rep = rank_jobs(sf, ctx, top=5)
    assert rep.rows and len(rep.rows) <= 5
    assert [r.score for r in rep.rows] == sorted((r.score for r in rep.rows), reverse=True)
    with sf() as s:
        top = s.get(Job, rep.rows[0].job_id)
        bd = top.score_breakdown
        assert top.score == rep.rows[0].score and bd["score"] == top.score
        assert "Cubres" in bd["components"]["skills"]["text"]
        senior = s.scalars(select(Job).where(Job.title.ilike("%senior%"))).first()
        assert senior.score is None and senior.score_breakdown["excluded"]
        first_scores = {j.id: j.score for j in s.scalars(select(Job))}
    # Segunda vez: la puntuación es idéntica.
    rep2 = rank_jobs(sf, ctx, top=5)
    assert [(r.job_id, r.score) for r in rep2.rows] == [(r.job_id, r.score) for r in rep.rows]
    with sf() as s:
        assert {j.id: j.score for j in s.scalars(select(Job))} == first_scores


def test_rank_unanalyzed(sf, ctx) -> None:
    rep = rank_jobs(sf, ctx)
    assert rep.unanalyzed == rep.scored > 0


def test_inactive_job_loses_stale_score(sf, ctx) -> None:
    rep = rank_jobs(sf, ctx)
    jid = rep.rows[0].job_id
    with sf() as s:
        s.get(Job, jid).is_active = False
        s.commit()
    rank_jobs(sf, ctx)
    with sf() as s:
        j = s.get(Job, jid)
        assert j.score is None and "oferta inactiva" in j.score_breakdown["excluded"]


# --------------------------------------------------------------------------- feedback


def test_rate_and_dislike_hides_from_rank(sf, ctx) -> None:
    rep = rank_jobs(sf, ctx, top=50)
    jid = rep.rows[0].job_id
    job = rate_job(sf, jid, "dislike")
    assert job.user_feedback is UserFeedback.DISLIKE and job.feedback_at is not None
    rep2 = rank_jobs(sf, ctx, top=50)
    assert jid not in [r.job_id for r in rep2.rows] and rep2.hidden_disliked == 1
    rep3 = rank_jobs(sf, ctx, top=50, include_disliked=True)
    assert jid in [r.job_id for r in rep3.rows]
    rate_job(sf, jid, "like")
    assert rank_jobs(sf, ctx, top=50).rows[0].feedback == "like"
    assert rate_job(sf, jid, "clear").user_feedback is None
    with pytest.raises(KeyError):
        rate_job(sf, 999, "like")
    with pytest.raises(ValueError):
        rate_job(sf, jid, "meh")
