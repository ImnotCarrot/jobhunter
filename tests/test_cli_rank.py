"""CLI jobs analyze / rank / rate / show sobre una BD temporal migrada (sin Ollama)."""

from pathlib import Path

import pytest
from conftest import patch_cli
from typer.testing import CliRunner

from jobhunter import cli
from jobhunter.config import AppConfig, ProfileConfig, Search
from jobhunter.cv.aliases import TechAliases
from jobhunter.cv.facts import build_facts
from jobhunter.cv.schema import load_master_cv
from jobhunter.db.migrate import upgrade_head
from jobhunter.llm.fake import FakeLLMClient
from jobhunter.pipeline.requirements import TASK
from jobhunter.services.ranking import ProfileData

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()

OFFER = (
    "Desarrollador Junior Python\n\nEn Acme buscamos un perfil recién titulado (DAM/DAW) para "
    "trabajar con Python, Django y PostgreSQL en remoto desde España. Valoramos Docker. "
    "Trabajarás en el equipo de backend desarrollando APIs para nuestros clientes y con "
    "revisiones de código, tests y despliegues. Ofrecemos formación y un mentor."
)
REQ = {
    "title": "Desarrollador Junior Python", "seniority": "junior", "min_years_experience": None,
    "must_have_skills": ["Python", "Django", "PostgreSQL", "AWS"],
    "nice_to_have_skills": ["Docker"], "spoken_languages": [{"lang": "español", "level": None}],
    "remote_type": "remote", "location": "España", "salary_min": None, "salary_max": None,
    "salary_currency": None, "offer_language": "es",
    "key_responsibilities": ["Desarrollar APIs"], "ats_keywords": ["Python", "Django"],
    "noise": "none", "noise_reason": None,
}  # fmt: skip


@pytest.fixture
def env(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'jh.db').as_posix()}"
    upgrade_head(url, ROOT)
    monkeypatch.setenv("JOBHUNTER_DB_URL", url)
    patch_cli(monkeypatch, "load_app_or_exit", lambda: AppConfig())
    search = Search(roles_include=["desarrollador"], languages_ok=["es", "en"])
    monkeypatch.setattr("jobhunter.services.jobs.load_search", lambda: search)
    aliases = TechAliases.load()
    cv = load_master_cv(ROOT / "tests" / "fixtures" / "master_cv.example.yaml", aliases)
    data = ProfileData(ProfileConfig(search=search), build_facts(cv, aliases), cv)
    monkeypatch.setattr("jobhunter.services.ranking.load_profile_data", lambda: data)
    fake = FakeLLMClient(responses={TASK: REQ})
    monkeypatch.setattr("jobhunter.llm.factory.get_llm_client", lambda *a, **k: fake)
    return fake


def test_analyze_rank_rate_show(env):
    r = runner.invoke(cli.app, ["jobs", "add", "--text", OFFER, "--company", "Acme"])
    assert r.exit_code == 0, r.output

    r = runner.invoke(cli.app, ["jobs", "analyze"])
    assert r.exit_code == 0, r.output
    assert "Analizadas 1" in r.output

    r = runner.invoke(cli.app, ["jobs", "analyze", "--new"])
    assert "Analizadas 0" in r.output and "ya al día 1" in r.output

    r = runner.invoke(cli.app, ["jobs", "rank", "--top", "5"])
    assert r.exit_code == 0, r.output
    assert "Acme" in r.output and "3/4 must" in r.output and "AWS" in r.output

    r = runner.invoke(cli.app, ["jobs", "show", "1"])
    assert r.exit_code == 0, r.output
    assert "Análisis LLM" in r.output and "Puntuación" in r.output
    assert "Cubres 3/4 must-have" in r.output and "te falta: AWS" in r.output

    r = runner.invoke(cli.app, ["jobs", "rate", "1", "dislike"])
    assert r.exit_code == 0 and "dislike" in r.output
    r = runner.invoke(cli.app, ["jobs", "rank", "--no-embed"])
    assert "1 ocultas por dislike" in r.output
    assert runner.invoke(cli.app, ["jobs", "rate", "1", "meh"]).exit_code == 2
    assert runner.invoke(cli.app, ["jobs", "rate", "99", "like"]).exit_code == 1
