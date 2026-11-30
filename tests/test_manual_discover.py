from pathlib import Path

import httpx
import pytest
import respx

from jobhunter.sources.base import SourceError
from jobhunter.sources.discover import discover, slug_variants
from jobhunter.sources.http import HttpClient
from jobhunter.sources.manual import ManualNeedsText, from_text, from_url

FIX = Path(__file__).parent / "fixtures" / "sources"


@pytest.fixture
def http():
    c = HttpClient(domain_delay_s=0, max_retries=0, sleep=lambda s: None)
    yield c
    c.close()


def test_from_text_uses_first_line_as_title():
    raw = from_text("\n# Desarrollador Junior Java\n\nBuscamos alguien con ganas de aprender Java.")
    assert raw.title == "Desarrollador Junior Java"
    assert raw.company == "(sin empresa)"
    assert raw.url.startswith("manual:")
    assert from_text(raw.description_text).external_id == raw.external_id  # estable


def test_from_text_too_short():
    with pytest.raises(SourceError):
        from_text("hola")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/123",
        "https://es.indeed.com/viewjob?jk=abc",
        "https://www.glassdoor.es/job-listing/x",
    ],
)
def test_blocked_sites_ask_for_text(http, url):
    with pytest.raises(ManualNeedsText, match="--text"):
        from_url(http, url)


@respx.mock
def test_robots_disallow_asks_for_text(http):
    respx.get("https://careers.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /jobs/\n")
    )
    with pytest.raises(ManualNeedsText, match="robots"):
        from_url(http, "https://careers.example.com/jobs/1")


@respx.mock
def test_jsonld_job_posting(http):
    respx.get("https://careers.example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://careers.example.com/o/123").mock(return_value=httpx.Response(
        200, text=(FIX / "manual_jsonld.html").read_text(encoding="utf-8"),
        headers={"content-type": "text/html; charset=utf-8"}))  # fmt: skip
    raw = from_url(http, "https://careers.example.com/o/123")
    assert raw.title == "Desarrollador/a Junior Python"
    assert raw.company == "Empresa Ficticia S.L."
    assert raw.location == "Valencia, ES" and raw.country_code == "ES"
    assert "recién titulado" in raw.description_html
    assert raw.extra["extracted"] == "json-ld"


@respx.mock
def test_html_without_content_asks_for_text(http):
    respx.get("https://spa.example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://spa.example.com/job/1").mock(return_value=httpx.Response(
        200, text="<html><body><div id='root'></div><script>app()</script></body></html>"))
    with pytest.raises(ManualNeedsText, match="JavaScript"):
        from_url(http, "https://spa.example.com/job/1")


@respx.mock
def test_html_main_fallback(http):
    body = "<p>" + "Programador junior con Java y Spring. " * 20 + "</p>"
    respx.get("https://jobs.example.org/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://jobs.example.org/1").mock(return_value=httpx.Response(
        200, text=f"<html><head><title>Programador Junior</title></head><body><nav>menú</nav>"
                  f"<main>{body}</main></body></html>"))  # fmt: skip
    raw = from_url(http, "https://jobs.example.org/1", company="Ejemplo")
    assert raw.title == "Programador Junior" and raw.company == "Ejemplo"
    assert "menú" not in raw.description_text


def test_slug_variants():
    v = slug_variants("Red Points")
    assert v[:4] == ["redpoints", "red-points", "red_points", "red"]
    assert "redpointshq" in v
    assert slug_variants("Fábrica Ñandú")[0] == "fabricanandu"
    assert slug_variants("!!!") == []


@respx.mock
def test_discover_reports_hits_and_skips_404(http):
    import json

    gh = json.loads((FIX / "greenhouse.json").read_text(encoding="utf-8"))
    respx.get("https://boards-api.greenhouse.io/v1/boards/cabify/jobs").mock(
        return_value=httpx.Response(200, json=gh))
    respx.get(url__regex=r"https://boards-api\.greenhouse\.io/.*").mock(
        return_value=httpx.Response(404))
    respx.get(url__regex=r"https://api\.lever\.co/.*").mock(return_value=httpx.Response(404))
    rep = discover(http, "Cabify", ats=["greenhouse", "lever"], slugs=["cabify", "cabifyhq"])
    assert rep.tried == 4
    assert [(h.ats, h.slug, h.count) for h in rep.hits] == [("greenhouse", "cabify", 3)]
    assert rep.hits[0].api_company_name == "Cabify"
    assert not rep.errors
