import json
import shutil
from datetime import date
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from jobhunter.cv.aliases import TechAliases
from jobhunter.cv.facts import build_facts, extract_numbers, generate_facts
from jobhunter.cv.interview import (
    add_bullet,
    add_entry,
    add_project,
    build_questions,
    remove_review_mark,
)
from jobhunter.cv.schema import CVError, load_master_cv
from jobhunter.cv.validate_master import validate_master

FIXTURE = Path(__file__).parent / "fixtures" / "master_cv.example.yaml"
TODAY = date(2026, 11, 30)


@pytest.fixture
def aliases(tmp_path: Path) -> TechAliases:
    return TechAliases.load(tmp_path / "none.yaml")


@pytest.fixture
def cv_file(tmp_path: Path) -> Path:
    p = tmp_path / "master_cv.yaml"
    shutil.copy(FIXTURE, p)
    return p


def _edit(path: Path, fn) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


# --------------------------------------------------------------------------- validate


def test_fixture_validates_with_few_warnings(cv_file, aliases) -> None:
    r = validate_master(cv_file, aliases, TODAY)
    assert r.ok
    msgs = [str(w) for w in r.warnings]
    # skills sin respaldo en ningún bullet/proyecto (SQL, HTML, Git, Linux)
    assert any("'Git' no tiene respaldo" in m for m in msgs)
    assert not any("bullet sin tecnologías" in m for m in msgs)


def test_gap_warnings(cv_file, aliases) -> None:
    def mutate(d):
        d["experience"][0]["bullets"][0]["tech"] = []
        d["experience"][0]["bullets"][1]["text"] = "TODO describir"
        d["projects"][1]["description"] = ""
        d["projects"][1]["bullets"] = []
        d["education"][0]["end"] = "2027-06"
        d["experience"][0]["end"] = ""
        d["summary_variants"] = []
        d["basics"]["email"] = ""
        d["projects"][0]["bullets"][1]["text"] = d["projects"][0]["bullets"][0]["text"]

    _edit(cv_file, mutate)
    r = validate_master(cv_file, aliases, TODAY)
    assert r.ok
    msgs = "\n".join(str(w) for w in r.warnings)
    for expected in [
        "experience[0].bullets[0] (exp_fct_b1): bullet sin tecnologías",
        "contiene un placeholder",
        "(prj_gastos): sin descripción",
        "(prj_gastos): sin bullets",
        "fecha de fin futura",
        "sin fecha de fin",
        "summary_variants: sin resumen",
        "basics.email: vacío",
        "texto duplicado de prj_padel_b1",
    ]:
        assert expected in msgs, expected
    # sin valores personales en los avisos de basics
    assert "@example.com" not in msgs


def test_review_marks_are_counted(cv_file, aliases) -> None:
    text = cv_file.read_text(encoding="utf-8").replace(
        'location: "Valencia, España"', 'location: "Valencia, España"  # REVISAR: dudoso', 1
    )
    cv_file.write_text(text, encoding="utf-8")
    r = validate_master(cv_file, aliases, TODAY)
    assert r.ok and len(r.review_lines) == 1
    assert any("REVISAR pendiente" in str(w) for w in r.warnings)
    remove_review_mark(cv_file, r.review_lines[0])
    assert validate_master(cv_file, aliases, TODAY).review_lines == []
    assert 'location: "Valencia, España"\n' in cv_file.read_text(encoding="utf-8")


def test_schema_errors(cv_file, aliases) -> None:
    _edit(cv_file, lambda d: d["experience"][0].update(start="2026-01", end="2025-01"))
    r = validate_master(cv_file, aliases, TODAY)
    assert not r.ok and "anterior a la de inicio" in str(r.errors[0])


def test_missing_file(tmp_path, aliases) -> None:
    r = validate_master(tmp_path / "nope.yaml", aliases)
    assert not r.ok and "cv import" in str(r.errors[0])


# --------------------------------------------------------------------------- facts


def test_extract_numbers() -> None:
    assert extract_numbers("del 40 % al 70% con 6 endpoints, 1.200 usuarios y 3,5 s; v2") == [
        "40%", "70%", "6", "1.200", "3,5"
    ]  # fmt: skip


def test_build_facts(aliases) -> None:
    cv = load_master_cv(FIXTURE, aliases)
    f = build_facts(cv, aliases, "abc")
    tech = f["technologies"]
    assert tech["JavaScript"]["aliases"][:2] == ["ECMAScript", "ES6"] or "JS" in tech[
        "JavaScript"]["aliases"]  # fmt: skip
    assert "exp_fct_b1" in tech["Django REST Framework"]["evidence"]
    assert tech["Git"]["evidence"] == [] and tech["Git"]["in_skills"]
    assert f["companies"] == ["Hortaliza Digital S.L. (ficticia)"]
    assert f["institutions"] == ["IES Politécnico Ficticio de Valencia"]
    assert f["projects"] == ["Gastos Compartidos CLI", "PadelBook"]
    assert {"value": "40%", "source_id": "exp_fct_b2",
            "path": "experience[0].bullets[1].text"} in f["numbers"]  # fmt: skip
    assert f["dates"]["exp_fct"] == {"start": "2025-03", "end": "2025-06"}
    assert f["certifications"][0]["issuer"] == "Cambridge English"
    assert f["source_sha256"] == "abc"


def test_generate_facts_is_deterministic(cv_file, tmp_path, aliases) -> None:
    out = tmp_path / "facts.json"
    f1, notes = generate_facts(cv_file, out, aliases)
    f2, _ = generate_facts(cv_file, out, aliases)
    f1.pop("generated_at"), f2.pop("generated_at")
    assert f1 == f2 and notes == []
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == 1


def test_generate_facts_refuses_invalid(cv_file, tmp_path, aliases) -> None:
    _edit(cv_file, lambda d: d["experience"][0].update(id="MAL ID"))
    with pytest.raises(CVError, match="corrígelos antes"):
        generate_facts(cv_file, tmp_path / "facts.json", aliases)
    assert not (tmp_path / "facts.json").exists()


# --------------------------------------------------------------------------- entrevista


def test_questions_target_gaps(aliases) -> None:
    cv = load_master_cv(FIXTURE, aliases)
    qs = build_questions(cv)
    assert qs[0].priority == 1
    targets = [q.target for q in qs]
    assert "exp_fct" not in targets  # ya tiene 3 bullets
    assert "projects" in targets  # menos de 3 proyectos
    assert any("«Git»" in q.text for q in qs)  # skill sin respaldo
    assert any(q.target == "edu_daw" for q in qs) is False  # tiene details


def test_add_bullet_keeps_comments_and_validates(cv_file, aliases) -> None:
    text = cv_file.read_text(encoding="utf-8")
    assert "# CV maestro de EJEMPLO" in text
    new_id = add_bullet(cv_file, "exp_fct", "Documenté la API con OpenAPI.", ["OpenAPI", "DRF"],
                        aliases=aliases)  # fmt: skip
    assert new_id == "exp_fct_b4"
    after = cv_file.read_text(encoding="utf-8")
    assert "# CV maestro de EJEMPLO" in after  # comentarios conservados
    cv = load_master_cv(cv_file, aliases)
    assert cv.experience[0].bullets[-1].tech == ["OpenAPI", "Django REST Framework"]
    with pytest.raises(CVError, match="ninguna experiencia"):
        add_bullet(cv_file, "no_existe", "x", [], aliases=aliases)


def test_add_project_and_entry(cv_file, aliases) -> None:
    for _ in range(2):
        pid = add_project(
            cv_file, "PadelBook", "Otra app", ["Flask"], bullets=[("API en Flask", ["Flask"])],
            aliases=aliases,
        )  # fmt: skip
    assert pid == "prj_padelbook_2"  # id único aunque el nombre se repita
    cid = add_entry(cv_file, "certifications", {"name": "Curso X", "issuer": "Y",
                                                 "date": "2024-05"}, aliases)  # fmt: skip
    assert cid == "cert_curso_x"
    cv = load_master_cv(cv_file, aliases)
    assert cv.projects[-1].bullets[0].id == "prj_padelbook_2_b1"
    assert cv.certifications[-1].date == "2024-05"


def test_add_invalid_entry_does_not_write(cv_file, aliases) -> None:
    before = cv_file.read_text(encoding="utf-8")
    with pytest.raises(CVError):
        add_entry(cv_file, "certifications", {"name": "X", "date": "mayo"}, aliases)
    assert cv_file.read_text(encoding="utf-8") == before


# --------------------------------------------------------------------------- CLI


@pytest.fixture
def home(tmp_path: Path, monkeypatch, cv_file) -> Path:
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / "data").mkdir()
    shutil.copy(cv_file, tmp_path / "data" / "master_cv.yaml")
    monkeypatch.setenv("JOBHUNTER_HOME", str(tmp_path))
    return tmp_path


def test_cli_validate_facts_questions(home: Path) -> None:
    from jobhunter.cli import app

    runner = CliRunner()
    r = runner.invoke(app, ["cv", "validate"])
    assert r.exit_code == 0, r.output
    assert "Esquema válido" in r.output
    r = runner.invoke(app, ["cv", "facts"])
    assert r.exit_code == 0, r.output
    assert (home / "data" / "facts.json").is_file()
    r = runner.invoke(app, ["cv", "questions"])
    assert r.exit_code == 0 and "crítica" in r.output


def test_cli_validate_fails_on_errors(home: Path) -> None:
    from jobhunter.cli import app

    (home / "data" / "master_cv.yaml").write_text("experience: [{id: 'MAL'}]\n", encoding="utf-8")
    r = CliRunner().invoke(app, ["cv", "validate"])
    assert r.exit_code == 1 and "id inválido" in r.output


def test_non_technical_experience_is_not_asked_for_tech(cv_file, aliases) -> None:
    def mutate(d):
        d["experience"].append({
            "id": "exp_almacen", "company": "Almacén", "role": "Mozo", "start": "2023",
            "end": "2023", "bullets": [{"id": "exp_almacen_b1", "text": "Carga y descarga de "
                                        "mercancía en turnos de mañana.", "tech": []}],
        })  # fmt: skip

    _edit(cv_file, mutate)
    cv = load_master_cv(cv_file, aliases)
    assert not any(q.target in {"exp_almacen", "exp_almacen_b1"} for q in build_questions(cv))
    msgs = [str(w) for w in validate_master(cv_file, aliases, TODAY).warnings]
    assert not any("exp_almacen_b1" in m and "sin tecnologías" in m for m in msgs)


def test_training_skills_need_no_evidence(cv_file, aliases) -> None:
    def mutate(d):
        d["skills"][2]["items"] = [{"name": "Git", "level": "formación"}, {"name": "Linux"}]

    _edit(cv_file, mutate)
    msgs = [str(w) for w in validate_master(cv_file, aliases, TODAY).warnings]
    assert not any("'Git' no tiene respaldo" in m for m in msgs)
    assert any("'Linux' no tiene respaldo" in m for m in msgs)
    cv = load_master_cv(cv_file, aliases)
    assert not any("«Git»" in q.text for q in build_questions(cv))
    facts = build_facts(cv, aliases)
    assert facts["technologies"]["Git"]["training_only"] is True
    assert facts["technologies"]["Python"]["training_only"] is False
