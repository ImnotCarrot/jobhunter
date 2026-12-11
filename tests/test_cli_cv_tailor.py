"""`jobhunter cv tailor` de extremo a extremo: BD temporal migrada, FakeLLM y Chromium real."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
from conftest import chromium_available, patch_cli
from sqlalchemy import select
from typer.testing import CliRunner

from jobhunter import cli
from jobhunter.config import AppConfig, ProfileConfig, Search
from jobhunter.cv.aliases import TechAliases
from jobhunter.cv.facts import build_facts
from jobhunter.cv.schema import load_master_cv
from jobhunter.db.migrate import upgrade_head
from jobhunter.db.models import Document, DocumentKind
from jobhunter.db.session import make_engine, make_sessionmaker
from jobhunter.llm.fake import FakeLLMClient
from jobhunter.pipeline.requirements import TASK
from jobhunter.services.ranking import ProfileData

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()
pytestmark = pytest.mark.skipif(not chromium_available(), reason="Chromium no instalado")

OFFER = (
    "Desarrollador Junior Python\n\nEn Acme buscamos un perfil recién titulado (DAM/DAW) para "
    "trabajar con Python, Django y PostgreSQL en remoto desde España. Valoramos Kubernetes. "
    "Trabajarás en el equipo de backend desarrollando APIs para nuestros clientes y con "
    "revisiones de código, tests y despliegues. Ofrecemos formación y un mentor."
)
REQ = {
    "title": "Desarrollador Junior Python", "seniority": "junior", "min_years_experience": None,
    "must_have_skills": ["Python", "Django", "PostgreSQL", "AWS"],
    "nice_to_have_skills": ["Kubernetes"], "spoken_languages": [{"lang": "español", "level": None}],
    "remote_type": "remote", "location": "España", "salary_min": None, "salary_max": None,
    "salary_currency": None, "offer_language": "es",
    "key_responsibilities": ["Desarrollar APIs"], "ats_keywords": ["Python", "Django"],
    "noise": "none", "noise_reason": None,
}  # fmt: skip
SUMMARY = ("Desarrolladora junior titulada en DAW, centrada en backend con Python, Django y "
           "PostgreSQL.")  # fmt: skip


def _items(user: str) -> dict[str, str]:
    return dict(re.findall(r"- key: (\S+) \(máx\. \d+ caracteres\)\n\s+texto: (.*)", user))


@pytest.fixture
def env(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'jh.db').as_posix()}"
    upgrade_head(url, ROOT)
    monkeypatch.setenv("JOBHUNTER_DB_URL", url)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr("jobhunter.services.cv_tailor.get_paths",
                        lambda: SimpleNamespace(data_dir=tmp_path / "data"))  # fmt: skip
    patch_cli(monkeypatch, "load_app_or_exit", lambda: AppConfig())
    search = Search(roles_include=["desarrollador"], languages_ok=["es", "en"])
    monkeypatch.setattr("jobhunter.services.jobs.load_search", lambda: search)
    aliases = TechAliases.load()
    cv = load_master_cv(ROOT / "tests" / "fixtures" / "master_cv.example.yaml", aliases)
    data = ProfileData(ProfileConfig(search=search), build_facts(cv, aliases), cv)
    monkeypatch.setattr("jobhunter.services.ranking.load_profile_data", lambda *a, **k: data)
    monkeypatch.setattr("jobhunter.services.cv_tailor.load_profile_data", lambda *a, **k: data)

    def bullets(system, user):
        return {"items": [{"key": k, "text": t} for k, t in _items(user).items()]}

    fake = FakeLLMClient(responses={
        TASK: REQ,
        "cv_select": {"summary_variant_id": "sum_backend",
                      "bullet_ids": ["exp_fct_b2", "exp_fct_b1", "exp_fct_b3"],
                      "project_ids": ["prj_padel", "prj_gastos"],
                      "skill_group_ids": ["sk_fw", "sk_lang", "sk_tools"],
                      "projects_before_experience": False},
        "cv_summary": {"text": SUMMARY},
        "cv_bullets": bullets,
    })  # fmt: skip
    monkeypatch.setattr("jobhunter.llm.factory.get_llm_client", lambda *a, **k: fake)
    r = runner.invoke(cli.app, ["jobs", "add", "--text", OFFER, "--company", "Acme"])
    assert r.exit_code == 0, r.output
    return tmp_path, url, fake


def test_cv_tailor_end_to_end(env) -> None:
    home, url, fake = env
    r = runner.invoke(cli.app, ["cv", "tailor", "1"])
    assert r.exit_code == 0, r.output
    assert "Validación anti-invención OK" in r.output and "1 página(s)" in r.output
    assert "No lo tienes: AWS" in r.output
    out = home / "data" / "output" / "1"
    for name in ("cv.pdf", "cv.json", "cv_diff.md", "report.json"):
        assert (out / name).is_file(), name
    # la oferta no estaba analizada: se analiza al vuelo
    assert any(c.task == TASK for c in fake.calls)

    with pymupdf.open(out / "cv.pdf") as d:
        text = d[0].get_text()
        assert d.page_count == 1
    assert SUMMARY in " ".join(text.split())
    snap = json.loads((out / "cv.json").read_text(encoding="utf-8"))
    assert snap["summary"]["text"] == SUMMARY and snap["lang"] == "es"
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["validation"]["ok"] and report["exported"]
    assert report["model"] == "fake-model" and "cv_select@" in report["prompt_version"]
    assert report["render"]["pages"] == 1 and report["selection"] == "llm"
    assert "+ ahora: " + SUMMARY in (out / "cv_diff.md").read_text(encoding="utf-8")

    sf = make_sessionmaker(make_engine(url))
    with sf() as s:
        docs = list(s.scalars(select(Document).order_by(Document.version)))
        assert [(d.kind, d.version) for d in docs] == [(DocumentKind.CV, 1)]
        assert docs[0].model == "fake-model" and docs[0].validator_report["ok"]
        assert docs[0].snapshot["job_id"] == 1 and docs[0].path_pdf.endswith("cv.pdf")

    r = runner.invoke(cli.app, ["cv", "tailor", "1", "--mode", "full", "--lang", "en"])
    assert r.exit_code == 0, r.output
    assert "modo full · idioma en" in r.output
    with sf() as s:
        assert [d.version for d in s.scalars(select(Document))] == [1, 2]


def test_cv_tailor_blocks_export_when_validation_fails(env, monkeypatch) -> None:
    home, url, _ = env
    from jobhunter.cv.validate import CVValidator, ValidationReport, Violation

    def broken(self, tcv):
        return ValidationReport([Violation("entity", "experience", "x", "cargo distinto")])

    monkeypatch.setattr(CVValidator, "check_tailored", broken)
    r = runner.invoke(cli.app, ["cv", "tailor", "1"])
    assert r.exit_code == 1 and "no se exporta el PDF" in r.output
    out = home / "data" / "output" / "1"
    assert (out / "report.json").is_file() and not (out / "cv.pdf").exists()
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["exported"] is False and report["validation"]["errors"]
    with make_sessionmaker(make_engine(url))() as s:
        assert not list(s.scalars(select(Document)))


def test_cv_tailor_bad_args_and_unknown_job(env) -> None:
    assert runner.invoke(cli.app, ["cv", "tailor", "1", "--mode", "xl"]).exit_code == 2
    assert runner.invoke(cli.app, ["cv", "tailor", "1", "--lang", "fr"]).exit_code == 2
    r = runner.invoke(cli.app, ["cv", "tailor", "99"])
    assert r.exit_code == 1 and "No existe la oferta #99" in r.output


def test_cv_tailor_without_llm(env) -> None:
    _, _, fake = env
    r = runner.invoke(cli.app, ["cv", "tailor", "1", "--no-llm"])
    assert r.exit_code == 0, r.output
    assert "selección reglas" in r.output and "0 llamada(s)" in r.output
    assert not fake.calls


def test_cv_note_reaches_prompts(env) -> None:
    _, _, fake = env
    r = runner.invoke(cli.app, ["cv", "tailor", "1", "--mode", "full", "--note", "Más breve"])
    assert r.exit_code == 0, r.output
    users = {c.task: c.user for c in fake.calls}
    assert "Más breve" in users["cv_summary"] and "Más breve" in users["cv_bullets"]
    assert "<indicacion_del_candidato>" in users["cv_summary"]


def test_cv_manual_edit_live_check_and_export(env) -> None:
    from jobhunter.services.cv_tailor import TailorError, export_manual_cv, open_cv_editor

    home, url, _ = env
    sf = make_sessionmaker(make_engine(url))
    with pytest.raises(TailorError, match="genéralo primero"):
        open_cv_editor(sf, 1, app_cfg=AppConfig())
    assert runner.invoke(cli.app, ["cv", "tailor", "1"]).exit_code == 0
    ed = open_cv_editor(sf, 1, app_cfg=AppConfig())
    paths = {p: (k, t) for p, k, t in ed.texts()}
    bullet = next(p for p, (k, _) in paths.items() if "exp_fct_b1" in p)
    assert "summary" in paths
    assert ed.check(bullet, paths[bullet][1]) == []
    bad = "Desarrollé 6 endpoints REST con Django REST Framework y Kubernetes."
    assert any(v.rule in ("tech", "offer_term") for v in ed.check(bullet, bad))

    res = export_manual_cv(sf, ed, {bullet: bad}, app_cfg=AppConfig())
    assert res.version == 2 and res.pages == 1
    assert res.report.warnings and not res.report.errors  # tu texto: avisos
    snap = json.loads((home / "data" / "output" / "1" / "cv.json").read_text(encoding="utf-8"))
    edited = [b for e in snap["experience"] for b in e["bullets"] if b["key"] == "exp_fct_b1"]
    assert edited[0]["status"] == "edited" and "Kubernetes" in edited[0]["text"]
    diff = (home / "data" / "output" / "1" / "cv_diff.md").read_text(encoding="utf-8")
    assert "editado a mano" in diff
    with sf() as s:
        doc = s.scalars(select(Document).where(Document.version == 2)).one()
        assert doc.model == "manual"
    with pytest.raises(TailorError, match="desconocidos"):
        export_manual_cv(sf, ed, {"nope": "x"}, app_cfg=AppConfig())
