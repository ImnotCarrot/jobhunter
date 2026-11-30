from pathlib import Path

import pymupdf
import pytest
import yaml

from jobhunter.cv.aliases import TechAliases
from jobhunter.cv.importer import (
    Grounder,
    ImportedCV,
    convert,
    extract_pdf,
    find_input_pdf,
    import_cv,
    slug,
)
from jobhunter.cv.schema import CVError, load_master_cv
from jobhunter.cv.yamlio import add_review_comment, count_review_marks, to_commented
from jobhunter.llm.fake import FakeLLMClient

# CV ficticio (mismos datos que tests/fixtures/master_cv.example.yaml, resumido)
CV_TEXT = """Lucía Ferrer Gil
Desarrolladora de software junior
lucia.ferrer@example.com · +34 600 000 000 · Valencia, España
github.com/example-lucia

PERFIL
Desarrolladora junior titulada en DAW, centrada en backend con Python y Django.

EXPERIENCIA
Desarrolladora web en prácticas (FCT) — Hortaliza Digital S.L.   03/2025 – 06/2025
- Desarrollé 6 endpoints REST con Django REST Framework para el módulo de pedidos.
- Escribí tests con pytest que elevaron la cobertura del 40 % al 70 %.

FORMACIÓN
CFGS Desarrollo de Aplicaciones Web (DAW) — IES Politécnico Ficticio   2023 – 2025

PROYECTOS
PadelBook — reservas de pistas de pádel. Django, PostgreSQL, Docker.

HABILIDADES
Python, JavaScript, SQL, Git, Docker

IDIOMAS
Español (nativo), Inglés (B2)
"""


def _imported(**overrides) -> dict:
    data = {
        "basics": {
            "name": "Lucía Ferrer Gil", "label": "Desarrolladora de software junior",
            "email": "lucia.ferrer@example.com", "phone": "+34 600 000 000",
            "location": "Valencia, España",
            "links": {"github": "github.com/example-lucia", "linkedin": "", "portfolio": ""},
        },
        "summary": (
            "Desarrolladora junior titulada en DAW, centrada en backend con Python y Django."
        ),
        "education": [{
            "institution": "IES Politécnico Ficticio",
            "degree": "CFGS Desarrollo de Aplicaciones Web (DAW)", "area": "", "location": "",
            "start": "2023", "end": "2025", "details": [],
        }],
        "experience": [{
            "company": "Hortaliza Digital S.L.", "role": "Desarrolladora web en prácticas (FCT)",
            "location": "", "start": "2025-03", "end": "2025-06",
            "bullets": [
                {"text": "Desarrollé 6 endpoints REST con Django REST Framework para el "
                         "módulo de pedidos.", "tech": ["DRF"]},
                {"text": "Escribí tests con pytest que elevaron la cobertura del 40 % al 70 %.",
                 "tech": ["pytest"]},
            ],
        }],
        "projects": [{
            "name": "PadelBook", "url": "", "description": "reservas de pistas de pádel.",
            "tech": ["Django", "PostgreSQL", "Docker"], "bullets": [],
        }],
        "skills": [{"category": "", "items": ["Python", "JS", "SQL", "Git", "Docker"]}],
        "languages": [{"lang": "Español", "level": "nativo"}, {"lang": "Inglés", "level": "B2"}],
        "certifications": [],
        "review": [],
    }  # fmt: skip
    data.update(overrides)
    return data


@pytest.fixture
def aliases(tmp_path: Path) -> TechAliases:
    return TechAliases.load(tmp_path / "none.yaml")


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(40, 40, 560, 800), CV_TEXT, fontsize=9, fontname="helv")
    out = tmp_path / "input" / "cv.pdf"
    out.parent.mkdir()
    doc.save(out)
    return out


def test_extract_pdf_text_and_pages(pdf: Path, tmp_path: Path) -> None:
    res = extract_pdf(pdf, tmp_path / "pages")
    assert "Hortaliza Digital" in res.text
    assert [p.name for p in res.pages] == ["page-1.png"]
    assert res.pages[0].stat().st_size > 1000


def test_extract_pdf_without_text(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page()
    empty = tmp_path / "empty.pdf"
    doc.save(empty)
    with pytest.raises(CVError, match="escaneo"):
        extract_pdf(empty, tmp_path / "pages")


def test_find_input_pdf(tmp_path: Path, pdf: Path) -> None:
    assert find_input_pdf(pdf.parent) == pdf
    (pdf.parent / "otro.pdf").write_bytes(b"%PDF")
    with pytest.raises(CVError, match="Hay 2 PDF"):
        find_input_pdf(pdf.parent)
    with pytest.raises(CVError, match="No hay ningún PDF"):
        find_input_pdf(tmp_path / "vacio")


def test_import_writes_valid_yaml_with_stable_ids(pdf: Path, tmp_path: Path, aliases) -> None:
    fake = FakeLLMClient(responses={"cv_import": _imported()})
    out = tmp_path / "data" / "master_cv.yaml"
    res = import_cv(fake, pdf, out, tmp_path / "pages", aliases=aliases, model_name="fake")
    cv = load_master_cv(out, aliases)
    assert cv.experience[0].id == "exp_hortaliza_digital_s_l"
    assert [b.id for b in cv.experience[0].bullets] == [
        "exp_hortaliza_digital_s_l_b1", "exp_hortaliza_digital_s_l_b2"
    ]
    assert cv.experience[0].bullets[0].tech == ["Django REST Framework"]  # alias DRF
    assert cv.summary_variants[0].id == "sum_main"
    assert cv.projects[0].id == "prj_padelbook"
    assert res.counts["bullets"] == 2
    assert res.review_marks == 0
    assert "CV maestro" in out.read_text(encoding="utf-8").splitlines()[0]
    # el prompt incluye el texto del PDF y la regla de no inventar
    call = fake.calls[0]
    assert "Hortaliza Digital" in call.user and "No inventes" in call.system
    # mismo input -> mismo YAML (ids estables)
    out2 = tmp_path / "data" / "otro.yaml"
    import_cv(fake, pdf, out2, tmp_path / "pages", aliases=aliases, model_name="fake")
    strip = lambda t: "\n".join(t.splitlines()[3:])  # noqa: E731  (cabecera con fecha)
    assert strip(out.read_text(encoding="utf-8")) == strip(out2.read_text(encoding="utf-8"))


def test_invented_values_are_flagged(pdf: Path, tmp_path: Path, aliases) -> None:
    data = _imported()
    data["experience"][0]["bullets"].append(
        {"text": "Lideré la migración a Kubernetes de 40 microservicios.", "tech": ["Kubernetes"]}
    )
    data["basics"]["links"]["linkedin"] = "linkedin.com/in/inventado"
    data["experience"][0]["start"] = "2025-02"  # el PDF dice 03/2025
    data["review"] = [{"path": "education[0].start", "reason": "año ambiguo"}]
    fake = FakeLLMClient(responses={"cv_import": data})
    out = tmp_path / "master_cv.yaml"
    res = import_cv(fake, pdf, out, tmp_path / "pages", aliases=aliases)
    text = out.read_text(encoding="utf-8")
    lines = {i: line for i, line in enumerate(text.splitlines(), 1)}
    flagged = [lines[i] for i in count_review_marks(text)]
    assert any("Kubernetes de 40" in line and "no aparece en el PDF" in line for line in flagged)
    assert any("- Kubernetes" in line and "tecnología" in line for line in flagged)
    assert any("linkedin:" in line for line in flagged)
    assert any("start: '2025-02'" in line or 'start: "2025-02"' in line
               or "start: 2025-02" in line for line in flagged)  # fmt: skip
    assert any("año ambiguo" in line for line in flagged)
    assert res.review_marks == len(flagged) == 5
    load_master_cv(out, aliases)  # sigue siendo válido


def test_unparseable_date_is_blanked_and_flagged(aliases) -> None:
    data = ImportedCV.model_validate(_imported())
    data.experience[0].start = "primavera 2025"
    conv = convert(data, CV_TEXT, aliases)
    assert conv.data["experience"][0]["start"] == ""
    assert ("experience[0]", "fecha no interpretable ('primavera 2025')") in conv.flags


def test_date_formats_are_normalized(aliases) -> None:
    data = ImportedCV.model_validate(_imported())
    data.experience[0].start = "03/2025"
    data.experience[0].end = "Actualidad"
    conv = convert(data, CV_TEXT, aliases)
    assert conv.data["experience"][0]["start"] == "2025-03"
    assert conv.data["experience"][0]["end"] == "present"


def test_no_overwrite_without_force(pdf: Path, tmp_path: Path, aliases) -> None:
    fake = FakeLLMClient(responses={"cv_import": _imported()})
    out = tmp_path / "master_cv.yaml"
    out.write_text("mis cambios\n", encoding="utf-8")
    with pytest.raises(CVError, match="--force"):
        import_cv(fake, pdf, out, tmp_path / "pages", aliases=aliases)
    assert fake.calls == []  # ni siquiera llama al LLM
    res = import_cv(fake, pdf, out, tmp_path / "pages", aliases=aliases, force=True)
    assert res.backup is not None and res.backup.read_text(encoding="utf-8") == "mis cambios\n"


def test_grounder(aliases) -> None:
    g = Grounder(CV_TEXT, aliases)
    assert g.has("hortaliza digital s.l.")
    assert g.has("Escribí tests con pytest que elevaron la cobertura del 40 % al 70 %.")
    assert not g.has("Lideré un equipo de 10 personas en Google")
    assert g.has_tech("JS")  # JavaScript aparece
    assert g.has_tech("Postgres")  # PostgreSQL aparece
    assert not g.has_tech("Java")  # no confundir con JavaScript
    assert g.has_date("2025-03") and g.has_date("2023") and g.has_date("present")
    assert not g.has_date("2025-02") and not g.has_date("2019")


def test_slug() -> None:
    assert slug("Hortaliza Digital S.L.") == "hortaliza_digital_s_l"
    assert slug("Ñandú & Cía") == "nandu_cia"
    assert slug("") == "item"


def test_review_comment_on_missing_path_climbs_to_ancestor() -> None:
    root = to_commented({"experience": [{"id": "x", "start": ""}]})
    assert add_review_comment(root, "experience[0].bullets[3].text", "dudoso")
    assert not add_review_comment(root, "noexiste[0].x", "dudoso")


def test_import_yaml_parses_with_pyyaml(pdf: Path, tmp_path: Path, aliases) -> None:
    fake = FakeLLMClient(responses={"cv_import": _imported()})
    out = tmp_path / "m.yaml"
    import_cv(fake, pdf, out, tmp_path / "pages", aliases=aliases)
    assert yaml.safe_load(out.read_text(encoding="utf-8"))["basics"]["location"]
