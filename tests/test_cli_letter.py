"""`jobhunter letter generate/export` de extremo a extremo: BD temporal, FakeLLM y Chromium real."""

import json
import zipfile
from types import SimpleNamespace
from xml.etree import ElementTree

import pymupdf
import pytest
from conftest import chromium_available
from sqlalchemy import select
from test_cli_cv_tailor import env  # noqa: F401  (fixture: BD + oferta #1 «Acme» + FakeLLM)
from test_letter_validate import P2, P3, P4, SIGN
from typer.testing import CliRunner

from jobhunter import cli
from jobhunter.db.models import Document, DocumentKind
from jobhunter.db.session import make_engine, make_sessionmaker
from jobhunter.letter.generate import TASK_CRITIQUE, TASK_DRAFT, TASK_REVISE

runner = CliRunner()
pytestmark = pytest.mark.skipif(not chromium_available(), reason="Chromium no instalado")

GREETING = "Hola, equipo de selección de Acme:"
P1 = (
    "Os escribo por el puesto de Desarrollador Junior Python en Acme. Me interesa que el equipo "
    "de backend desarrolle APIs para vuestros clientes con revisiones de código, tests y "
    "despliegues, porque es justo la forma de trabajar en la que quiero seguir creciendo."
)
GOOD = {"greeting": GREETING, "paragraphs": [P1, P2, P3, P4], "sign_off": SIGN}
INVENTED = "Acme es la empresa líder del sector y tiene clientes como Inditex."
BAD = {**GOOD, "paragraphs": [P1 + " " + INVENTED, P2, P3, P4]}


@pytest.fixture
def lenv(env, monkeypatch):  # noqa: F811
    home, url, fake = env
    cfg = home / "config"
    cfg.mkdir()
    (cfg / "voice.md").write_text("## Tono\nDirecto.\n", encoding="utf-8")
    monkeypatch.setattr("jobhunter.services.letter.get_paths",
                        lambda: SimpleNamespace(data_dir=home / "data",
                                                config_dir=cfg))  # fmt: skip
    from jobhunter.services import ranking

    monkeypatch.setattr("jobhunter.services.letter.load_profile_data", ranking.load_profile_data)
    fake.responses |= {TASK_DRAFT: BAD, TASK_CRITIQUE: {"issues": []}, TASK_REVISE: GOOD}
    return home, url, fake


def flat(text: str) -> str:
    return " ".join(text.split())


def _docs(url):
    with make_sessionmaker(make_engine(url))() as s:
        return [(d.kind, d.version) for d in s.scalars(select(Document).order_by(Document.id))]


def test_letter_generate_end_to_end(lenv) -> None:
    home, url, fake = lenv
    r = runner.invoke(cli.app, ["letter", "generate", "1", "--note", "Me lo recomendó Marta."])
    assert r.exit_code == 0, r.output
    assert "CV adaptado generado" in flat(r.output) and "Validación OK" in flat(r.output)
    out = home / "data" / "output" / "1"
    for name in ("cv.pdf", "cv.json", "letter.md", "letter.json", "letter.pdf", "letter.docx",
                 "letter_report.json"):  # fmt: skip
        assert (out / name).is_file(), name
    assert _docs(url) == [(DocumentKind.CV, 1), (DocumentKind.LETTER, 1)]

    with pymupdf.open(out / "letter.pdf") as d:
        assert d.page_count == 1
        text = " ".join(d[0].get_text().split())
    assert "LUCÍA FERRER GIL" in text.upper() and "Candidatura: Desarrollador Junior Python" in text
    assert P2[:60] in text and GREETING in text

    with zipfile.ZipFile(out / "letter.docx") as z:
        assert z.testzip() is None
        root = ElementTree.fromstring(z.read("word/document.xml"))
    texts = "".join(t.text or "" for t in root.iter(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"))  # fmt: skip
    assert P1 in texts and "Lucía Ferrer Gil" in texts

    rep = json.loads((out / "letter_report.json").read_text(encoding="utf-8"))
    assert rep["exported"] and rep["validation"]["ok"] and rep["cv_source"] == "generated"
    assert "letter_draft@" in rep["prompt_version"] and rep["stages"][0]["errors"]
    md = (out / "letter.md").read_text(encoding="utf-8")
    assert P1 in md and "⟦" not in md
    draft_call = next(c for c in fake.calls if c.task == TASK_DRAFT)
    assert "Me lo recomendó Marta." in draft_call.user and "Directo." in draft_call.system

    # segunda vez: reutiliza el CV adaptado y crea la versión 2 de la carta
    r = runner.invoke(cli.app, ["letter", "generate", "1"])
    assert r.exit_code == 0, r.output
    assert "CV adaptado existente" in flat(r.output)
    assert _docs(url)[-1] == (DocumentKind.LETTER, 2)


def test_letter_blocked_then_manual_edit_and_export(lenv) -> None:
    home, url, fake = lenv
    fake.responses[TASK_REVISE] = BAD
    r = runner.invoke(cli.app, ["letter", "generate", "1"])
    assert r.exit_code == 1, r.output
    assert "no se exportan PDF ni DOCX" in flat(r.output) and "company_claim" in flat(r.output)
    out = home / "data" / "output" / "1"
    assert not (out / "letter.pdf").exists() and not (out / "letter.docx").exists()
    md = (out / "letter.md").read_text(encoding="utf-8")
    assert f"⟦{INVENTED}⟧" in md and "PROBLEMAS" in md
    assert all(k != DocumentKind.LETTER for k, _ in _docs(url))

    # edito letter.md (quito la frase inventada pero dejo otra cosa dudosa) y exporto
    edited = md.replace(f" ⟦{INVENTED}⟧", " Tengo muchas ganas de empezar.")
    (out / "letter.md").write_text(edited, encoding="utf-8")
    r = runner.invoke(cli.app, ["letter", "export", "1"])
    assert r.exit_code == 0, r.output
    assert (out / "letter.pdf").is_file() and (out / "letter.docx").is_file()
    assert _docs(url)[-1] == (DocumentKind.LETTER, 1)
    meta = json.loads((out / "letter.json").read_text(encoding="utf-8"))
    assert meta["edited"] and "Tengo muchas ganas de empezar." in meta["body"]["paragraphs"][0]


def test_letter_lang_mismatch_regenerates_cv(lenv) -> None:
    home, url, _ = lenv
    assert runner.invoke(cli.app, ["cv", "tailor", "1"]).exit_code == 0
    r = runner.invoke(cli.app, ["letter", "generate", "1", "--lang", "en"])
    assert r.exit_code == 0, r.output
    assert "idioma en" in flat(r.output) and "CV adaptado generado" in flat(r.output)
    assert [v for k, v in _docs(url) if k == DocumentKind.CV] == [1, 2]


def test_letter_bad_args_and_unknown_job(lenv) -> None:
    assert runner.invoke(cli.app, ["letter", "generate", "1", "--lang", "fr"]).exit_code == 2
    r = runner.invoke(cli.app, ["letter", "generate", "99"])
    assert r.exit_code == 1 and "No existe la oferta #99" in flat(r.output)
    r = runner.invoke(cli.app, ["letter", "export", "1"])
    assert r.exit_code == 1 and "letter generate 1" in flat(r.output)


def test_letter_live_checker_and_save(lenv) -> None:
    from jobhunter.config import AppConfig
    from jobhunter.services.letter import (
        LetterError,
        letter_checker,
        read_letter_md,
        save_letter_md,
    )

    home, url, _ = lenv
    sf = make_sessionmaker(make_engine(url))
    data = home / "data"
    assert read_letter_md(1, data_dir=data) is None
    with pytest.raises(LetterError):
        letter_checker(sf, 1, app_cfg=AppConfig())
    assert runner.invoke(cli.app, ["letter", "generate", "1"]).exit_code == 0
    md = read_letter_md(1, data_dir=data)
    check = letter_checker(sf, 1, app_cfg=AppConfig())
    assert check(md).ok
    rep = check(md.replace(P1, P1 + " " + INVENTED))
    assert any(v.rule == "company_claim" for v in rep.violations)
    assert rep.ok  # en tu texto: avisos, no errores
    save_letter_md(1, md + "\n", data_dir=data)
    assert read_letter_md(1, data_dir=data).endswith("\n")
    with pytest.raises(LetterError):
        save_letter_md(1, "", data_dir=data)
