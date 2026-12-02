"""Límite geográfico: nada fuera de Europa."""

from __future__ import annotations

import pytest

from jobhunter.config import Search
from jobhunter.db.models import RemoteType
from jobhunter.pipeline.geo import outside_europe, restriction_in_text
from jobhunter.pipeline.normalize import NormalizedJob
from jobhunter.pipeline.relevance import assess


@pytest.mark.parametrize(
    "text",
    [
        "Buscamos dev. Debes residir en Chile para esta posición.",
        "Candidates must be based in the United States.",
        "Must be authorized to work in Canada.",
        "Ubicación: Bogotá, Colombia\nJornada completa",
        "We are hiring in Mexico only.",
        "Solo residentes en Argentina.",
    ],
)
def test_text_restriction_outside_europe(text: str) -> None:
    assert restriction_in_text(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Debes residir en España o en cualquier país de Europa.",
        "Candidates must be based in the US or Europe.",
        "Nuestros clientes están en USA y Chile, pero el equipo está en Madrid.",
        "Remote within the EU. We have offices in Mexico and Germany.",
        "",
    ],
)
def test_text_without_restriction_is_ok(text: str) -> None:
    assert restriction_in_text(text) is None


def test_structured_fields() -> None:
    assert outside_europe(location="Remote - Chile")
    assert outside_europe(location="New York, NY")
    assert outside_europe(country_code="US")
    assert outside_europe(title="Desarrollador Full-Stack (USA)")
    assert outside_europe(extra_location="Santiago, Chile")
    assert outside_europe(location="Remote - US or Europe") is None
    assert outside_europe(location="Madrid, Spain", country_code="ES") is None
    assert outside_europe(location="Lagos, Portugal") is None
    assert outside_europe(location=None) is None


def _job(**kw) -> NormalizedJob:
    base = dict(
        source="x", external_id="1", url="https://e.com/1", title="Backend Developer",
        company="Acme", scope=None, location=None, remote_type=RemoteType.UNKNOWN,
        in_spain=False, description_text="", description_html=None, posted_at=None,
        content_hash="h",
    )  # fmt: skip
    base.update(kw)
    return NormalizedJob(**base)


def test_assess_rejects_chile_in_description_without_location() -> None:
    job = _job(description_text="Trabajo 100% remoto. Debes residir en Chile.")
    rel = assess(job, Search())
    assert not rel.relevant
    assert "fuera de Europa" in rel.reason


def test_assess_keeps_unknown_location_without_signal() -> None:
    assert assess(_job(description_text="Python y SQL."), Search()).relevant


def test_europe_only_can_be_disabled() -> None:
    from jobhunter.config import Locations

    s = Search(locations=Locations(europe_only=False))
    assert assess(_job(description_text="Debes residir en Chile."), s).relevant


def test_european_location_beats_description() -> None:
    desc = "Must be based in New York for the onsite weeks."
    assert outside_europe(location="Dublin, Ireland", text=desc) is None
    assert outside_europe(location="Home based - Worldwide", text=desc) is None
    assert outside_europe(location=None, text=desc) is not None


def test_latam_board_without_location_needs_europe_signal() -> None:
    assert outside_europe(location="Remoto", text="Full-stack con Node.", source="getonbrd")
    assert outside_europe(
        location=None, text="Equipo en Madrid, remoto.", source="getonbrd"
    ) is None
    assert outside_europe(location=None, text="Full-stack con Node.", source="greenhouse") is None


def test_unknown_location_only_non_europe_mentions() -> None:
    assert outside_europe(location=None, text="Clientes en Chile y Colombia.") is not None
    assert outside_europe(location=None, text="Clientes en Chile y Alemania.") is None
