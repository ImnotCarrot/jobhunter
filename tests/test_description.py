from jobhunter.cv.aliases import get_aliases
from jobhunter.pipeline.highlight import EDUCATION, EXPERIENCE, TECH, find_highlights
from jobhunter.pipeline.sections import (
    ABOUT,
    BENEFITS,
    REQUIREMENTS,
    RESPONSIBILITIES,
    STACK,
    parse_sections,
)  # fmt: skip
from jobhunter.services import tracking as t
from jobhunter.ui import theme
from jobhunter.ui.description import description_html

OFFER = """Somos un equipo pequeño.

Responsabilidades:
Desarrollar APIs.
Revisar código.

Requisitos
- 1 año de experiencia
- Grado en Ingeniería Informática o FP DAW/DAM
- Bootcamp valorado

What we offer
• Remoto"""


def test_sections_are_ordered_and_listed():
    found = parse_sections(OFFER)
    assert [s.kind for s in found] == [ABOUT, RESPONSIBILITIES, REQUIREMENTS, BENEFITS]
    resp = found[1].blocks
    assert [b.kind for b in resp] == ["ul"] and resp[0].items == [
        "Desarrollar APIs.", "Revisar código."]  # fmt: skip
    assert found[2].blocks[0].items[0] == "1 año de experiencia"


def test_dense_paragraph_is_split_without_losing_text():
    text = "Trabajarás en un producto con mucha gente usándolo cada día. " * 15
    blocks = parse_sections(text)[0].blocks
    assert len(blocks) > 1
    assert " ".join(b.items[0] for b in blocks) == text.strip()


def test_inline_heading_and_inline_bullets():
    found = parse_sections("Requisitos: Java • SQL • Git")
    assert found[0].kind == REQUIREMENTS and found[0].blocks[0].items == ["Java", "SQL", "Git"]


def test_highlights():
    text = "Sin experiencia. Grado en Ingeniería Informática, FP DAW/DAM, React y SQL."
    found = {(text[a:b], k) for a, b, k in find_highlights(text, get_aliases())}
    assert ("Sin experiencia", EXPERIENCE) in found
    assert ("Grado en Ingeniería Informática", EDUCATION) in found
    assert ("FP DAW/DAM", EDUCATION) in found
    assert ("React", TECH) in found and ("SQL", TECH) in found


def test_html_uses_brand_color_adds_stack_and_escapes_source():
    html = description_html(
        'Usamos <b style="font-family:Comic">Python</b> y Git.', plain_colors=False)  # fmt: skip
    assert theme.PRIMARY in html and "line-height:160%" in html
    assert "Stack tecnológico" in html and "&lt;b style=" in html and "<b " not in html
    assert theme.PRIMARY not in description_html("Python", plain_colors=True)
    assert STACK == "stack"


def test_excerpt_is_truncated():
    html = description_html("palabra " * 1000, limit=200, plain_colors=False)
    assert html.count("palabra") < 40 and "…" in html


def test_inbox_hides_discarded_by_experience(sqlite_sessionmaker):
    from jobhunter.db.models import Job, Seniority

    with sqlite_sessionmaker() as s:
        for i, level in enumerate((Seniority.JUNIOR, Seniority.SENIOR), 1):
            s.add(Job(source="x", external_id=str(i), url="u", title="Dev", company="A",
                      seniority=level, score_breakdown={"excluded": ["seniority senior"]}
                      if level is Seniority.SENIOR else {}))  # fmt: skip
        s.commit()
    assert [r.job_id for r in t.inbox(sqlite_sessionmaker)] == [1]
    only = t.inbox(sqlite_sessionmaker, t.InboxFilters(seniority=["senior"]))
    assert [r.job_id for r in only] == [2]
