import copy
from pathlib import Path

import pytest
import yaml

from jobhunter.cv.aliases import TechAliases, norm_key
from jobhunter.cv.schema import CVError, date_key, load_master_cv, parse_master_cv

FIXTURE = Path(__file__).parent / "fixtures" / "master_cv.example.yaml"


@pytest.fixture
def data() -> dict:
    return yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def aliases(tmp_path: Path) -> TechAliases:
    return TechAliases.load(tmp_path / "no_existe.yaml")


def test_fixture_is_valid(aliases) -> None:
    cv = load_master_cv(FIXTURE, aliases)
    assert cv.basics.name == "Lucía Ferrer Gil"
    assert len(cv.all_ids()) == 16
    assert cv.experience[0].bullets[0].id == "exp_fct_b1"
    assert "Django" in cv.used_tech()


def test_duplicate_ids_report_paths_not_values(data, aliases) -> None:
    data["projects"][0]["bullets"][0]["id"] = "exp_fct_b1"
    with pytest.raises(CVError, match=r"ids repetidos en experience\[0\]\.bullets\[0\] y "
                       r"projects\[0\]\.bullets\[0\]"):  # fmt: skip
        parse_master_cv(data, aliases)


def test_bad_id_format(data, aliases) -> None:
    data["experience"][0]["id"] = "Exp FCT"
    with pytest.raises(CVError, match=r"experience\[0\]\.id: id inválido"):
        parse_master_cv(data, aliases)


def test_errors_do_not_leak_values(data, aliases) -> None:
    data["basics"]["email"] = ["no-es-texto@example.com"]
    data["experience"][0]["start"] = "marzo 2025"
    with pytest.raises(CVError) as exc:
        parse_master_cv(data, aliases)
    msg = str(exc.value)
    assert "experience[0].start" in msg
    assert "no-es-texto" not in msg and "marzo" not in msg


@pytest.mark.parametrize("value", ["2025", "2025-03", "2025-03-14", 2025])
def test_valid_dates(data, aliases, value) -> None:
    data["experience"][0]["start"] = value
    data["experience"][0]["end"] = "2026"
    cv = parse_master_cv(data, aliases)
    assert cv.experience[0].start == str(value)


@pytest.mark.parametrize("word", ["present", "Actualidad", "presente", "current"])
def test_present_end(data, aliases, word) -> None:
    data["experience"][0]["end"] = word
    assert parse_master_cv(data, aliases).experience[0].end == "present"


@pytest.mark.parametrize("value", ["2025-13", "25-03", "03/2025", "2025-03-32"])
def test_invalid_dates(data, aliases, value) -> None:
    data["education"][0]["end"] = value
    with pytest.raises(CVError, match=r"education\[0\]\.end"):
        parse_master_cv(data, aliases)


def test_end_before_start(data, aliases) -> None:
    data["experience"][0]["start"] = "2025-06"
    data["experience"][0]["end"] = "2025-03"
    with pytest.raises(CVError, match="anterior a la de inicio"):
        parse_master_cv(data, aliases)
    # mismo mes o fin parcial dentro del año: válido
    data["experience"][0]["end"] = "2025"
    parse_master_cv(data, aliases)


def test_yaml_dates_parsed_as_date_objects(aliases, tmp_path: Path) -> None:
    text = FIXTURE.read_text(encoding="utf-8").replace('end: "2025-06"\n    location: "Valencia"',
                                                       'end: 2025-06-30\n    location: "Valencia"')
    p = tmp_path / "cv.yaml"
    p.write_text(text, encoding="utf-8")
    assert load_master_cv(p, aliases).experience[0].end == "2025-06-30"


def test_tech_is_normalized_and_deduplicated(data, aliases) -> None:
    data["experience"][0]["bullets"][0]["tech"] = ["JS", "javascript", "Postgres", "K8s", "Foo"]
    data["skills"][0]["items"] = [{"name": "ts"}, {"name": "node"}]
    cv = parse_master_cv(data, aliases)
    assert cv.experience[0].bullets[0].tech == ["JavaScript", "PostgreSQL", "Kubernetes", "Foo"]
    assert [i.name for i in cv.skills[0].items] == ["TypeScript", "Node.js"]


def test_unknown_field_rejected(data, aliases) -> None:
    bad = copy.deepcopy(data)
    bad["experience"][0]["empresa"] = "x"
    with pytest.raises(CVError, match="campo desconocido"):
        parse_master_cv(bad, aliases)


def test_date_key() -> None:
    assert date_key("2025") == (2025, 1, 1)
    assert date_key("2025", end=True) == (2025, 12, 31)
    assert date_key("present") == (9999, 12, 31)
    assert date_key("") is None


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CVError, match="cv import"):
        load_master_cv(tmp_path / "nope.yaml")


# --------------------------------------------------------------------------- alias


def test_alias_normalization(aliases) -> None:
    for raw, expected in [
        ("JS", "JavaScript"), ("ts", "TypeScript"), ("postgres", "PostgreSQL"),
        ("K8S", "Kubernetes"), ("NodeJS", "Node.js"), ("node.js", "Node.js"),
        ("dotnet", ".NET"), ("C#", "C#"), ("c++", "C++"), ("C", "C"),
        ("Spring boot", "Spring Boot"), ("docker-compose", "Docker Compose"),
        ("  Some   Tool ", "Some Tool"),
    ]:  # fmt: skip
        assert aliases.normalize(raw) == expected, raw
    assert aliases.is_known("golang") and not aliases.is_known("Some Tool")
    assert "JS" in aliases.aliases_for("javascript")


def test_norm_key_keeps_plus_and_hash() -> None:
    assert len({norm_key("C"), norm_key("C++"), norm_key("C#")}) == 3


def test_user_aliases_are_merged(tmp_path: Path) -> None:
    user = tmp_path / "tech_aliases.yaml"
    user.write_text("JavaScript: [Vanilla JS]\nMi Framework: [MiFW]\n", encoding="utf-8")
    a = TechAliases.load(user)
    assert a.normalize("vanilla js") == "JavaScript"
    assert a.normalize("JS") == "JavaScript"  # conserva los alias base
    assert a.normalize("mifw") == "Mi Framework"


def test_user_aliases_bad_format(tmp_path: Path) -> None:
    user = tmp_path / "tech_aliases.yaml"
    user.write_text("JavaScript: JS\n", encoding="utf-8")
    with pytest.raises(ValueError, match="deben ser una lista"):
        TechAliases.load(user)


def test_discontinuous_periods(data, aliases) -> None:
    exp = data["experience"][0]
    exp.pop("start"), exp.pop("end")
    exp["periods"] = [
        {"start": "2024-05", "end": "2024-09"},
        {"start": "2025-06", "end": "2025-10"},
    ]
    cv = parse_master_cv(data, aliases)
    assert (cv.experience[0].start, cv.experience[0].end) == ("2024-05", "2025-10")
    exp["periods"].reverse()
    with pytest.raises(CVError, match="ordenado y sin solapes"):
        parse_master_cv(data, aliases)
    exp["periods"].reverse()
    exp["start"] = "2024-01"
    with pytest.raises(CVError, match="deben coincidir"):
        parse_master_cv(data, aliases)


def test_basics_extras(data, aliases) -> None:
    data["basics"]["extras"] = ["Carné de conducir B"]
    assert parse_master_cv(data, aliases).basics.extras == ["Carné de conducir B"]
