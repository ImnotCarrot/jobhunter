"""CLI de ofertas sobre una BD temporal migrada (sin red)."""

from pathlib import Path

import pytest
from conftest import patch_cli
from typer.testing import CliRunner

from jobhunter import cli
from jobhunter.config import AppConfig, Search
from jobhunter.db.migrate import upgrade_head

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()

OFFER = (
    "Desarrollador Junior Java\n\nEn Acme buscamos un perfil sin experiencia previa (DAM/DAW) para "
    "trabajar con Java, Spring Boot y SQL en Madrid. Modelo híbrido."
)


@pytest.fixture
def db(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'jh.db').as_posix()}"
    upgrade_head(url, ROOT)
    monkeypatch.setenv("JOBHUNTER_DB_URL", url)
    patch_cli(monkeypatch, "load_app_or_exit", lambda: AppConfig())
    monkeypatch.setattr("jobhunter.services.jobs.load_search",
                        lambda: Search(roles_include=["desarrollador"]))  # fmt: skip
    return url


def test_add_list_show_runs(db):
    r = runner.invoke(cli.app, ["jobs", "add", "--text", OFFER, "--company", "Acme"])
    assert r.exit_code == 0, r.output
    assert "Añadida" in r.output and "junior" in r.output

    r = runner.invoke(cli.app, ["jobs", "add", "--text", OFFER, "--company", "Acme"])
    assert "Ya existía" in r.output

    r = runner.invoke(cli.app, ["jobs", "list", "--new", "--since", "1h",
                                "--seniority", "junior,unknown"])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "Acme" in r.output and "Junior" in r.output and "1 oferta" in r.output

    r = runner.invoke(cli.app, ["jobs", "list", "--seniority", "senior"])
    assert "No hay ofertas" in r.output

    r = runner.invoke(cli.app, ["jobs", "show", "1"])
    assert r.exit_code == 0 and "sin experiencia" in r.output and "Experiencia" in r.output

    r = runner.invoke(cli.app, ["runs", "list"])
    assert r.exit_code == 0 and "manual" in r.output


def test_add_from_stdin(db):
    r = runner.invoke(cli.app, ["jobs", "add", "--text", "-"], input=OFFER)
    assert r.exit_code == 0, r.output


def test_add_blocked_url_asks_for_text(db):
    r = runner.invoke(cli.app, ["jobs", "add", "--url", "https://www.linkedin.com/jobs/view/1"])
    assert r.exit_code == 3 and "--text" in r.output


def test_invalid_filters(db):
    assert runner.invoke(cli.app, ["jobs", "list", "--seniority", "guru"]).exit_code == 1
    assert runner.invoke(cli.app, ["jobs", "list", "--since", "ayer"]).exit_code == 1
    assert runner.invoke(cli.app, ["jobs", "show", "999"]).exit_code == 1


def test_fetch_unknown_source(db):
    r = runner.invoke(cli.app, ["jobs", "fetch", "--source", "linkedin"])
    assert r.exit_code == 1 and "desconocida" in r.output


def test_config_get(monkeypatch):
    patch_cli(monkeypatch, "load_app_or_exit", lambda: AppConfig())
    r = runner.invoke(cli.app, ["config", "get", "collection.schedule_hours"])
    assert r.exit_code == 0 and r.output.strip() == "6"
    r = runner.invoke(cli.app, ["config", "get", "collection.min_interval_minutes.remotive"])
    assert r.output.strip() == "360"
    assert runner.invoke(cli.app, ["config", "get", "collection.nope"]).exit_code == 1
