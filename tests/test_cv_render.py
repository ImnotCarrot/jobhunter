"""Render HTML → PDF con Playwright: texto extraíble, fuente embebida, control de páginas."""

import pymupdf
import pytest
from conftest import chromium_available, load_example_cv

from jobhunter.cv.labels import fmt_periods, fmt_range
from jobhunter.cv.render import (
    BASE_FONT_PT,
    TEMPLATES_DIR,
    _font_steps,
    fit_and_render,
    link_href,
    open_renderer,
    render_html,
    trim_once,
)
from jobhunter.cv.tailored import base_from_master

needs_chromium = pytest.mark.skipif(not chromium_available(), reason="Chromium no instalado")


def _text(pdf: bytes) -> str:
    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        return "\n".join(p.get_text() for p in d)


def _fonts(pdf: bytes) -> set[str]:
    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        return {f[3].split("+")[-1] for p in d for f in p.get_fonts()}


def test_dates_and_labels() -> None:
    assert fmt_range("2025-03", "2025-06", "es") == "Marzo 2025 – Junio 2025"
    assert fmt_range("2024", "present", "en") == "2024 – Present"
    assert fmt_periods([("2024-05", "2024-09"), ("2025-06", "2025-10")], "es") == (
        "Mayo 2024 – Septiembre 2024 y Junio 2025 – Octubre 2025"
    )


def test_html_is_ats_friendly(example_cv) -> None:
    cv, _ = example_cv
    html = render_html(base_from_master(cv, 1, "es", "light"))
    assert "<table" not in html and "<img" not in html
    assert "<h2>Experiencia laboral</h2>" in html and "<ul>" in html
    assert "font-family: 'Carlito'" in html
    en = render_html(base_from_master(cv, 1, "en", "light"))
    assert "<h2>Work experience</h2>" in en and "<h2>Education</h2>" in en


def test_html_disables_ligatures_for_ats(example_cv) -> None:
    # With the "fi" ligature (U+FB01) pdfminer/pypdf read "gráﬁcas" and ATS keyword search fails.
    cv, _ = example_cv
    html = render_html(base_from_master(cv, 1, "es", "light"))
    assert "font-variant-ligatures: none" in html
    letter_css = (TEMPLATES_DIR.parent.parent / "letter" / "templates" / "letter.css").read_text(
        encoding="utf-8"
    )
    assert "font-variant-ligatures: none" in letter_css


def test_contact_links_are_clickable() -> None:
    assert link_href("ana@example.com") == "mailto:ana@example.com"
    assert link_href("github.com/ana") == "https://github.com/ana"
    assert link_href("https://ana.dev/") == "https://ana.dev/"
    assert link_href("600 00 00 00") == ""
    assert link_href("Murcia") == ""
    assert link_href("Carné de conducir") == ""


def test_font_steps_never_below_minimum() -> None:
    steps = _font_steps(9.5)
    assert steps[0] == (BASE_FONT_PT, 1.0) and steps[-1][0] == 9.5
    assert all(f >= 9.5 for f, _ in steps)


def test_trim_order(aliases) -> None:
    def mutate(d):
        d["experience"].append({
            "id": "exp_bar", "company": "Bar Ficticio", "role": "Camarera", "start": "2022-06",
            "end": "2022-09", "bullets": [{"id": "exp_bar_b1", "text": "Atención en barra."},
                                          {"id": "exp_bar_b2", "text": "Cobro en caja."}],
        })  # fmt: skip

    cv, _ = load_example_cv(aliases, mutate)
    t = base_from_master(cv, 1, "es", "light")
    first = trim_once(t)
    assert first.id == "exp_bar_b2"  # primero, la experiencia no técnica
    second = trim_once(t)
    assert second.kind == "bullet" and second.id.startswith(("exp_fct", "prj_"))


@needs_chromium
def test_pdf_has_extractable_text_and_embedded_font(example_cv) -> None:
    cv, _ = example_cv
    with open_renderer() as r:
        res = fit_and_render(r, base_from_master(cv, 1, "es", "light"), max_pages=1)
    assert res.pages == 1 and res.fits and res.font_pt == BASE_FONT_PT and not res.omitted
    text = _text(res.pdf)
    assert "LUCÍA FERRER GIL" in text and "EXPERIENCIA LABORAL" in text
    assert "Desarrollé 6 endpoints REST" in text and "Marzo 2025 – Junio 2025" in text
    assert any(f.startswith("Carlito") for f in _fonts(res.pdf))


@needs_chromium
def test_long_cv_is_compacted_then_trimmed_to_max_pages(aliases) -> None:
    def mutate(d):
        exp = d["experience"][0]
        for i in range(4, 40):
            exp["bullets"].append({
                "id": f"exp_fct_x{i}",
                "text": f"Tarea adicional número {i} con Python y Django para el módulo de pedidos "
                        "de la tienda online, con revisión de código en equipo.",
                "tech": ["Python", "Django"],
            })  # fmt: skip

    cv, _ = load_example_cv(aliases, mutate)
    with open_renderer() as r:
        res = fit_and_render(r, base_from_master(cv, 1, "es", "light"), max_pages=1,
                             min_font_pt=9.5)  # fmt: skip
        assert res.pages == 1 and res.fits
        assert res.font_pt == 9.5  # compactó hasta el mínimo antes de recortar
        assert res.omitted and all(o.kind == "bullet" for o in res.omitted)
        assert {o.id for o in res.omitted} <= {f"exp_fct_x{i}" for i in range(4, 40)} | {
            "exp_fct_b1", "exp_fct_b2", "exp_fct_b3", "prj_padel_b1", "prj_padel_b2"}
        assert len(res.cv.omitted) == len(res.omitted)
        two = fit_and_render(r, base_from_master(cv, 1, "es", "light"), max_pages=2)
        assert two.pages <= 2
