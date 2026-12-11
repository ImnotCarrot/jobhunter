"""Jooble con una respuesta real recortada (2026-12-03). Sin red."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from jobhunter.sources import jooble
from jobhunter.sources.base import FetchContext, SourceError
from jobhunter.sources.http import HttpClient, HttpSettings, safe_url

DATA = json.loads(
    (Path(__file__).parent / "fixtures" / "sources" / "jooble.json").read_text(encoding="utf-8")
)
KEY = "clave-secreta-123"


@pytest.fixture
def http():
    with HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda _s: None) as client:
        yield client


def test_parse() -> None:
    jobs = jooble.parse_jooble(DATA, "developer")
    assert len(jobs) == 4
    j = jobs[0]
    assert j.source == "jooble" and j.title and j.company and j.url.startswith("https://")
    assert j.description_html and j.extra["truncated_description"]
    assert all("Kingdom" not in (x.location or "") for x in jobs)
    assert jooble.parse_jooble({"jobs": [{"id": 1}]}) == []


@respx.mock
def test_fetch_dedups_across_queries_and_stops_at_total(http) -> None:
    route = respx.post(jooble.JOOBLE_API.format(key=KEY)).mock(
        return_value=httpx.Response(200, json={**DATA, "totalCount": 4})
    )
    results = list(jooble.JoobleSource(KEY, queries=("a", "b")).fetch(FetchContext(http=http)))
    assert [len(r.jobs) for r in results] == [4, 0]
    assert route.call_count == 2  # una página por consulta
    assert json.loads(route.calls[0].request.content) == {
        "keywords": "a", "location": "Spain", "page": "1"
    }


@respx.mock
def test_key_never_appears_in_errors(http) -> None:
    respx.post(jooble.JOOBLE_API.format(key=KEY)).mock(return_value=httpx.Response(403))
    (res,) = jooble.JoobleSource(KEY, queries=("a",)).fetch(FetchContext(http=http))
    assert res.error and "403" in res.error and KEY not in res.error
    assert safe_url(f"https://jooble.org/api/{KEY}") == "https://jooble.org/api/***"


def test_from_env_requires_key(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("JOBHUNTER_HOME", str(tmp_path))
    monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    with pytest.raises(SourceError, match="JOOBLE_API_KEY"):
        jooble.JoobleSource.from_env()
