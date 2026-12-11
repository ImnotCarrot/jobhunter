"""Capgemini con respuestas reales recortadas (2026-12-03). Sin red."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from jobhunter.sources import capgemini
from jobhunter.sources.base import FetchContext
from jobhunter.sources.http import HttpClient, HttpSettings

DATA = json.loads(
    (Path(__file__).parent / "fixtures" / "sources" / "capgemini.json").read_text(encoding="utf-8")
)


@pytest.fixture
def http():
    with HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda _s: None) as client:
        yield client


def test_parse() -> None:
    job = capgemini.parse_job(DATA["list"]["items"][0], DATA["detail"])
    assert job and job.source == "capgemini" and job.country_code == "ES"
    assert job.url.startswith("https://www.capgemini.com/jobs/")
    assert job.location.endswith("España") and job.description_text
    assert job.extra["seniority_hint"] == "experienced"
    assert capgemini.parse_job({"id": "x"}, {}) is None


@respx.mock
def test_broken_detail_keeps_the_rest_and_marks_incomplete(http) -> None:
    first, second = (f"{capgemini.CAPGEMINI_API}/{i['id']}" for i in DATA["list"]["items"])
    respx.get(first).mock(return_value=httpx.Response(200, json=DATA["detail"]))
    respx.get(second).mock(return_value=httpx.Response(404))
    respx.get(url__startswith=f"{capgemini.CAPGEMINI_API}?").mock(
        return_value=httpx.Response(200, json=DATA["list"])
    )
    (res,) = capgemini.CapgeminiSource().fetch(FetchContext(http=http))
    assert res.ok and len(res.jobs) == 1 and not res.complete


@respx.mock
def test_listing_error_is_reported(http) -> None:
    respx.get(url__startswith=capgemini.CAPGEMINI_API).mock(return_value=httpx.Response(500))
    (res,) = capgemini.CapgeminiSource().fetch(FetchContext(http=http))
    assert res.error and "500" in res.error
