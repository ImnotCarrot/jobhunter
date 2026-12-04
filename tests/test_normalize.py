from datetime import UTC, datetime

import pytest

from jobhunter.db.models import RemoteType
from jobhunter.pipeline.normalize import (
    detect_remote_type,
    html_to_text,
    is_spain,
    normalize,
    parse_date,
)
from jobhunter.sources.base import RawJob


def test_html_to_text_blocks_lists_and_scripts():
    html = (
        "<h2>Sobre el puesto</h2><p>Buscamos&nbsp;dev.</p><ul><li>Java</li><li>SQL</li></ul>"
        "<script>alert(1)</script><style>p{}</style><p>Fin</p>"
    )
    text = html_to_text(html)
    assert text.splitlines()[0] == "Sobre el puesto"
    assert "Buscamos dev." in text
    assert "• Java" in text and "• SQL" in text
    assert "alert" not in text and "p{}" not in text
    assert "\n\n\n" not in text


def test_html_to_text_double_escaped_greenhouse():
    assert html_to_text("&lt;p&gt;Hola &amp;amp; adiós&lt;/p&gt;") == "Hola & adiós"


def test_html_to_text_escaped_body_with_real_footer():
    raw = "&lt;div&gt;&lt;ul&gt;&lt;li&gt;Java&lt;/li&gt;&lt;/ul&gt;&lt;/div&gt;<p></a>"
    assert html_to_text(raw) == "• Java"


def test_html_to_text_escaped_body_starting_with_any_tag():
    raw = "&lt;blockquote&gt;Hola&lt;/blockquote&gt;<p></a>"
    assert html_to_text(raw) == "Hola"


def test_html_to_text_keeps_escaped_markup_mentioned_in_real_html():
    assert html_to_text("<p>Usamos la etiqueta &lt;div&gt;</p>") == "Usamos la etiqueta <div>"


def test_html_to_text_truncated_tag():
    assert html_to_text('<p>Texto</p><p style="color: red; --tw') == "Texto"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-11-12T05:34:57-05:00", datetime(2026, 11, 12, 10, 34, 57, tzinfo=UTC)),
        ("2026-11-06T15:16:54.143+00:00", datetime(2026, 11, 6, 15, 16, 54, 143000, tzinfo=UTC)),
        ("2026-11-23T12:13:17.082Z", datetime(2026, 11, 23, 12, 13, 17, 82000, tzinfo=UTC)),
        ("2026-11-27 15:40:24 UTC", datetime(2026, 11, 27, 15, 40, 24, tzinfo=UTC)),
        ("2026-05-29", datetime(2026, 5, 29, tzinfo=UTC)),
        (1759237893950, datetime(2025, 9, 30, 13, 11, 33, 950000, tzinfo=UTC)),  # ms (Lever)
        (1796049053, datetime(2026, 11, 30, 14, 30, 53, tzinfo=UTC)),  # s (Arbeitnow)
        ("1796049053", datetime(2026, 11, 30, 14, 30, 53, tzinfo=UTC)),
        ("2026-11-25T11:26:35", datetime(2026, 11, 25, 11, 26, 35, tzinfo=UTC)),  # sin zona
        ("no es una fecha", None),
        (None, None),
    ],
)
def test_parse_date(value, expected):
    assert parse_date(value) == expected


@pytest.mark.parametrize(
    ("loc", "cc", "expected"),
    [
        ("Madrid", None, True),
        ("Barcelona - Cataluña", None, True),
        ("Remote Spain", None, True),
        ("A Coruña, España", None, True),
        ("Málaga", None, True),
        ("Paris", "ES", True),
        ("Bogotá", None, False),
        ("Lisbon", None, False),
        ("Santiago de Chile", None, False),
        (None, None, False),
    ],
)
def test_is_spain(loc, cc, expected):
    assert is_spain(loc, cc) is expected


@pytest.mark.parametrize(
    ("hint", "title", "loc", "text", "expected"),
    [
        ("remote", "Dev", "Madrid", "", RemoteType.REMOTE),
        ("Hybrid", "Dev", "London", "", RemoteType.HYBRID),
        ("OnSite", "Dev", None, "", RemoteType.ONSITE),
        (True, "Dev", None, "", RemoteType.REMOTE),
        ("unspecified", "Backend Dev (Remoto)", None, "", RemoteType.REMOTE),
        (None, "Backend Developer", "Madrid (Híbrido)", "", RemoteType.HYBRID),
        (None, "Dev", "Valencia", "Trabajo presencial en oficina", RemoteType.UNKNOWN),
        (None, "Dev", "Valencia", "Modelo híbrido: 2 días en oficina", RemoteType.HYBRID),
        (None, "Dev", "Remote - Europe", "", RemoteType.REMOTE),
        (None, "Dev", "Madrid", "Somos una empresa 100% remota", RemoteType.REMOTE),
        (None, "Dev", "Madrid", "", RemoteType.UNKNOWN),
    ],
)
def test_detect_remote_type(hint, title, loc, text, expected):
    assert detect_remote_type(hint, title, loc, text) is expected


def test_normalize_full_job():
    raw = RawJob(
        source="greenhouse", external_id=123, url=" https://x.io/jobs/1 ",
        title="  Junior   Backend Developer ", company="ACME &amp; Co", scope="acme",
        location="Madrid, Spain", description_html="<p>Python y SQL</p>",
        posted_at="2026-11-01T10:00:00Z",
    )  # fmt: skip
    n = normalize(raw)
    assert n.external_id == "123"
    assert n.title == "Junior Backend Developer"
    assert n.company == "ACME & Co"
    assert n.url == "https://x.io/jobs/1"
    assert n.in_spain and n.description_text == "Python y SQL"
    assert n.posted_at == datetime(2026, 11, 1, 10, tzinfo=UTC)
    assert len(n.content_hash) == 64
    raw.description_html = "<p>Python, SQL y Docker</p>"
    assert normalize(raw).content_hash != n.content_hash
