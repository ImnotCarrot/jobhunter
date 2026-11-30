from pathlib import Path

import pytest
import yaml

from jobhunter.llm.base import LLMClient
from jobhunter.llm.bench import load_job_fixtures
from jobhunter.llm.errors import StructuredOutputError
from jobhunter.llm.fake import FakeLLMClient
from jobhunter.pipeline.requirements import (
    TASK,
    JobRequirements,
    build_extract_messages,
    extract_requirements,
)

FIXTURES = Path(__file__).parent / "fixtures"

SAMPLE = {
    "title": "Junior Python Developer",
    "seniority": "junior",
    "min_years_experience": None,
    "must_have_skills": ["Python", "Django"],
    "nice_to_have_skills": ["Docker"],
    "spoken_languages": [{"lang": "Español", "level": "nativo"}],
    "remote_type": "remote",
    "location": "España",
    "salary_min": 22000,
    "salary_max": 26000,
    "salary_currency": "EUR",
    "offer_language": "es",
    "key_responsibilities": ["Desarrollar APIs"],
}


def test_fake_client_satisfies_protocol() -> None:
    assert isinstance(FakeLLMClient(), LLMClient)


def test_extract_requirements_with_fake() -> None:
    fake = FakeLLMClient(responses={TASK: SAMPLE})
    req = extract_requirements(fake, "  Oferta de prueba  ")
    assert req.seniority == "junior"
    assert req.must_have_skills == ["Python", "Django"]
    call = fake.calls[0]
    assert call.task == TASK and call.schema == "JobRequirements"
    assert "Oferta de prueba" in call.user and "<oferta>" in call.user
    assert "no lo inventes" in call.system


def test_fake_invalid_response_raises() -> None:
    fake = FakeLLMClient(responses={TASK: {"title": "x"}})
    with pytest.raises(StructuredOutputError):
        extract_requirements(fake, "x")


def test_fake_callable_and_text_and_embed() -> None:
    fake = FakeLLMClient(responses={"t": lambda s, u: f"{s}|{u}"})
    assert fake.generate_text("a", "b", task="t") == "a|b"
    v1, v2, v3 = fake.embed(["hola", "hola", "adiós"])
    assert v1 == v2 != v3 and len(v1) == 8
    with pytest.raises(KeyError):
        fake.generate_text("a", "b", task="otra")


def test_prompt_version_is_reported() -> None:
    _, _, version = build_extract_messages("x")
    assert "+" in version


def test_schema_rejects_extra_and_bad_enums() -> None:
    with pytest.raises(ValueError):
        JobRequirements.model_validate({**SAMPLE, "seniority": "intern"})
    with pytest.raises(ValueError):
        JobRequirements.model_validate({**SAMPLE, "inventado": 1})


def test_job_fixtures_are_well_formed() -> None:
    jobs = load_job_fixtures(FIXTURES / "jobs")
    assert len(jobs) == 10
    langs = {j.expected["offer_language"] for j in jobs}
    seniorities = {j.expected["seniority"] for j in jobs}
    modes = {j.expected["remote_type"] for j in jobs}
    assert langs == {"es", "en"}
    assert seniorities == {"junior", "mid", "senior"}
    assert modes == {"remote", "hybrid", "onsite"}
    assert any(j.noise for j in jobs) and not all(j.noise for j in jobs)
    for j in jobs:
        assert len(j.text) > 300
        assert j.expected["must_skills"]
        assert "min_years" in j.expected


def test_master_cv_example_is_fictional_yaml() -> None:
    data = yaml.safe_load((FIXTURES / "master_cv.example.yaml").read_text(encoding="utf-8"))
    assert {"basics", "experience", "projects", "skills", "education"} <= set(data)
    assert data["basics"]["email"].endswith("@example.com")
    ids = [b["id"] for e in data["experience"] for b in e["bullets"]]
    assert len(ids) == len(set(ids))
