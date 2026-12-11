"""cv/tailor.py con FakeLLMClient: selección por ids, reintentos con feedback, fallback."""

import json
import re

import pytest

from jobhunter.config import MatchingConfig, Search
from jobhunter.cv.tailor import Candidate, JobInfo, TailorOptions, selection_model, tailor_cv
from jobhunter.cv.validate import CVValidator
from jobhunter.llm.errors import OllamaUnavailableError
from jobhunter.llm.fake import FakeLLMClient
from jobhunter.pipeline.match import build_context
from jobhunter.pipeline.requirements import JobRequirements

SUMMARY_OK = ("Desarrolladora junior titulada en DAW, centrada en backend con Python, Django y "
              "Django REST Framework, con tests en pytest.")  # fmt: skip


def req(must, nice=(), lang="es", **kw) -> JobRequirements:
    return JobRequirements(
        title="Junior", seniority="junior", must_have_skills=list(must),
        nice_to_have_skills=list(nice), remote_type="remote", offer_language=lang,
        ats_keywords=kw.get("ats", []),
    )  # fmt: skip


BACKEND = JobInfo(1, "Junior Backend Developer", "Acme", "Python, Django, PostgreSQL.",
                  req(["Python", "Django", "PostgreSQL"], ["Kubernetes"]))  # fmt: skip
FRONTEND = JobInfo(2, "Junior Frontend Developer", "Beta", "React, JavaScript, CSS.",
                   req(["React", "JavaScript", "CSS"], ["Figma"]))  # fmt: skip


@pytest.fixture
def env(example_cv, aliases):
    cv, facts = example_cv
    ctx = build_context(Search(), MatchingConfig(), aliases, facts)

    def run(job, llm, **opts):
        v = CVValidator(cv, facts, aliases, job_company=job.company, job_text=job.description,
                        offer_terms=["Kubernetes"])  # fmt: skip
        res = tailor_cv(Candidate(cv, facts, aliases, ctx), job, v, llm, TailorOptions(**opts))
        return res, v

    return cv, run


def selection(**over):
    base = {
        "summary_variant_id": "sum_backend",
        "bullet_ids": ["exp_fct_b2", "exp_fct_b1"],
        "project_ids": ["prj_gastos", "prj_padel"],
        "skill_group_ids": ["sk_tools", "sk_lang", "sk_fw"],
        "projects_before_experience": False,
    }
    base.update(over)
    return base


def items_from(user: str) -> dict[str, str]:
    """Extrae {key: texto} del prompt de cv_bullets."""
    return dict(re.findall(r"- key: (\S+) \(máx\. \d+ caracteres\)\n\s+texto: (.*)", user))


def respond_items(fn):
    def respond(system, user):
        pairs = items_from(user).items()
        return {"items": [{"key": k, "text": fn(k, t, system)} for k, t in pairs]}

    return respond


def test_selection_schema_only_allows_real_ids(env) -> None:
    cv, _ = env
    schema = selection_model(cv)
    js = json.dumps(schema.model_json_schema())
    assert "exp_fct_b1" in js and "prj_padel" in js
    with pytest.raises(ValueError):
        schema.model_validate(selection(bullet_ids=["exp_inventado"]))


def test_light_reorders_and_adapts_summary_without_touching_bullets(env) -> None:
    cv, run = env
    fake = FakeLLMClient(responses={"cv_select": selection(), "cv_summary": {"text": SUMMARY_OK}})
    res, v = run(BACKEND, fake)
    t = res.cv
    assert res.selection_source == "llm"
    assert [b.key for b in t.experience[0].bullets] == ["exp_fct_b2", "exp_fct_b1", "exp_fct_b3"]
    assert [p.id for p in t.projects] == ["prj_gastos", "prj_padel"]
    assert [g.id for g in t.skills] == ["sk_tools", "sk_lang", "sk_fw"]
    assert t.summary.text == SUMMARY_OK and t.summary.status == "rewritten"
    assert all(b.text == b.original for e in t.experience for b in e.bullets)
    assert {i.name for g in t.skills for i in g.items if i.highlighted} >= {"Python", "Django"}
    assert not any(c.task == "cv_bullets" for c in fake.calls)
    assert v.check_tailored(t).ok


def test_summary_retry_with_feedback_then_accepted(env) -> None:
    _, run = env
    answers = iter([{"text": SUMMARY_OK + " Experiencia con Kubernetes."}, {"text": SUMMARY_OK}])
    fake = FakeLLMClient(responses={"cv_select": selection(),
                                    "cv_summary": lambda s, u: next(answers)})  # fmt: skip
    res, _ = run(BACKEND, fake)
    calls = [c for c in fake.calls if c.task == "cv_summary"]
    assert len(calls) == 2
    assert "Kubernetes" not in calls[0].user.split("<resumen_base>")[1]
    assert "problemas" in calls[1].user and "Kubernetes" in calls[1].user  # feedback
    # la oferta lo pide y no lo tienes: se avisa al LLM desde el principio
    assert "NO lo tiene" in calls[0].user and "Kubernetes" in calls[0].user
    assert res.cv.summary.text == SUMMARY_OK
    assert res.outcomes[0].attempts == 2


def test_summary_falls_back_to_original_after_retries(env) -> None:
    cv, run = env
    fake = FakeLLMClient(responses={
        "cv_select": selection(),
        "cv_summary": {"text": "Desarrolladora senior con 5 años de experiencia en AWS."},
    })  # fmt: skip
    res, v = run(BACKEND, fake)
    assert sum(c.task == "cv_summary" for c in fake.calls) == 3  # 1 + 2 reintentos
    assert res.cv.summary.text == cv.summary_variants[0].text
    assert res.cv.summary.status == "fallback"
    assert [o.key for o in res.fallbacks] == ["summary"]
    assert v.check_tailored(res.cv).ok


def test_full_mode_rewrites_and_falls_back_per_bullet(env) -> None:
    cv, run = env

    def rewrite(key, text, system):
        if key == "exp_fct_b1":  # siempre inventa una tecnología
            return text.replace("Django REST Framework", "Django REST Framework y Docker")
        if key == "exp_fct_b2":
            return "Elevé del 40 % al 70 % la cobertura del módulo de pedidos con tests en pytest."
        return text

    fake = FakeLLMClient(responses={"cv_select": selection(), "cv_summary": {"text": SUMMARY_OK},
                                    "cv_bullets": respond_items(rewrite)})  # fmt: skip
    res, v = run(BACKEND, fake, mode="full")
    by = {b.key: b for e in res.cv.experience for b in e.bullets}
    assert by["exp_fct_b1"].status == "fallback" and by["exp_fct_b1"].text == by[
        "exp_fct_b1"].original  # fmt: skip
    assert by["exp_fct_b2"].status == "rewritten" and by["exp_fct_b2"].text.startswith("Elevé")
    assert "exp_fct_b1" in [o.key for o in res.fallbacks]
    # el segundo intento solo reenvía el bullet que falló, con su problema
    calls = [c for c in fake.calls if c.task == "cv_bullets"]
    retry = [c for c in calls if "Docker" in c.user]
    assert retry and set(items_from(retry[0].user)) == {"exp_fct_b1"}
    assert v.check_tailored(res.cv).ok


def test_translation_to_english(env) -> None:
    cv, run = env
    english = {
        "exp_fct_b2": "Wrote pytest tests that raised orders module coverage from 40% to 70%.",
        "summary": "Junior developer with a DAW degree.",
        "role:exp_fct": "Web developer intern (FCT work placement)",
    }

    def translate(key, text, system):
        assert "inglés" in system
        return english.get(key, text)

    fake = FakeLLMClient(responses={"cv_select": selection(), "cv_summary": {"text": SUMMARY_OK},
                                    "cv_bullets": respond_items(translate)})  # fmt: skip
    res, v = run(BACKEND, fake, lang="en")
    t = res.cv
    assert t.lang == "en" and t.source_lang == "es"
    by = {b.key: b for e in t.experience for b in e.bullets}
    assert by["exp_fct_b2"].status == "translated"
    # el cargo también se traduce; el del maestro se conserva y se sigue validando
    exp = t.experience[0]
    assert exp.role == cv.experience[0].role and exp.role_text.status == "translated"
    assert exp.display_role == english["role:exp_fct"]
    # el resumen se adapta en español y luego se traduce
    assert t.summary.text == english["summary"] and t.summary.status == "rewritten"
    summary_call = next(c for c in fake.calls if c.task == "cv_summary")
    assert "español" in summary_call.system
    assert v.check_tailored(t).ok


def test_selection_failures_fall_back_to_rules(env) -> None:
    _, run = env
    bad_ids = FakeLLMClient(responses={"cv_select": selection(bullet_ids=["no_existe"]),
                                       "cv_summary": {"text": SUMMARY_OK}})  # fmt: skip
    res, _ = run(BACKEND, bad_ids)
    assert res.selection_source == "rules" and any("reglas" in n for n in res.notes)

    class Down(FakeLLMClient):
        def generate_structured(self, *a, **k):
            raise OllamaUnavailableError("caído")

    res, v = run(BACKEND, Down())
    assert res.selection_source == "rules" and res.cv.summary.status == "original"
    assert v.check_tailored(res.cv).ok


def test_two_offers_give_different_cvs(env) -> None:
    _, run = env
    a, _ = run(BACKEND, None)
    b, _ = run(FRONTEND, None)
    hl = lambda r: {i.name for g in r.cv.skills for i in g.items if i.highlighted}  # noqa: E731
    order = lambda r: [b.key for b in r.cv.experience[0].bullets]  # noqa: E731
    assert hl(a) != hl(b) and "React" in hl(b) and "Django" in hl(a)
    assert order(a)[0] == "exp_fct_b1" and order(b)[0] == "exp_fct_b3"
    assert a.cv.skills[0].id != b.cv.skills[0].id or order(a) != order(b)


def test_without_llm_nothing_is_generated(env) -> None:
    cv, run = env
    res, v = run(BACKEND, None, lang="en")
    assert res.llm_calls == 0 and res.selection_source == "rules"
    assert any("no se traduce" in n for n in res.notes)
    assert all(b.text == b.original for e in res.cv.experience for b in e.bullets)
    assert v.check_tailored(res.cv).ok


def test_role_stays_spanish_when_offer_is_spanish_and_falls_back_if_rejected(env) -> None:
    cv, run = env
    fake = FakeLLMClient(responses={"cv_select": selection(), "cv_summary": {"text": SUMMARY_OK}})
    res, v = run(BACKEND, fake)  # idioma del maestro: no se traduce nada
    assert res.cv.experience[0].display_role == cv.experience[0].role

    def bad(key, text, system):  # el modelo infla el cargo al traducir: se rechaza
        return "Senior web developer" if key == "role:exp_fct" else text

    fake = FakeLLMClient(responses={"cv_select": selection(), "cv_summary": {"text": SUMMARY_OK},
                                    "cv_bullets": respond_items(bad)})  # fmt: skip
    res, v = run(BACKEND, fake, lang="en")
    exp = res.cv.experience[0]
    assert exp.role_text.status == "fallback" and exp.display_role == cv.experience[0].role
    assert v.check_tailored(res.cv).ok
