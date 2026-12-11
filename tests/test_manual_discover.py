from pathlib import Path

import httpx
import pytest
import respx

from jobhunter.sources.base import SourceError
from jobhunter.sources.discover import discover, slug_variants
from jobhunter.sources.http import HttpClient, HttpSettings
from jobhunter.sources.manual import ManualNeedsText, from_text, from_url

FIX = Path(__file__).parent / "fixtures" / "sources"


@pytest.fixture
def http():
    c = HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda s: None)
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


# --------------------------------------------------------------------------- Fase 8: discover


def test_find_ats_links_in_career_page():
    from jobhunter.sources.discover import find_ats_links

    html = """
    <a href="https://boards.greenhouse.io/acme">Jobs</a>
    <a href="https://jobs.lever.co/acme-co?lever-source=web">Lever</a>
    <iframe src="https://boards.greenhouse.io/embed/job_board?for=embedded"></iframe>
    <a href="https://jobs.ashbyhq.com/Acme">Ashby</a>
    <a href="https://acme.recruitee.com/o/dev">Rec</a><a href="https://www.recruitee.com/">no</a>
    <a href="https://acme-es.jobs.personio.de/job/1">P</a>
    <a href="https://careers.smartrecruiters.com/AcmeSL">SR</a>
    <a href="https://example.com/boards.greenhouse.io">texto suelto</a>
    """
    assert find_ats_links(html) == [
        ("greenhouse", "acme"), ("lever", "acme-co"), ("greenhouse", "embedded"),
        ("ashby", "Acme"), ("recruitee", "acme"), ("personio", "acme-es"),
        ("smartrecruiters", "AcmeSL"),
    ]  # fmt: skip


@respx.mock
def test_discover_with_site_probes_linked_ats_first(http):
    import json

    gh = json.loads((FIX / "greenhouse.json").read_text(encoding="utf-8"))
    respx.get("https://acme.example/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://acme.example/careers").mock(return_value=httpx.Response(
        200, text='<a href="https://boards.greenhouse.io/acme-careers-x">Empleo</a>'))
    respx.get(url__regex=r"https://acme\.example/.*").mock(return_value=httpx.Response(404))
    respx.get("https://boards-api.greenhouse.io/v1/boards/acme-careers-x/jobs").mock(
        return_value=httpx.Response(200, json=gh))
    respx.get(url__regex=r"https://boards-api\.greenhouse\.io/.*").mock(
        return_value=httpx.Response(404))
    rep = discover(http, "Acme", ats=["greenhouse"], site="acme.example")
    via = "enlace en la web de la empresa"
    assert [(h.slug, h.via) for h in rep.hits] == [("acme-careers-x", via)]


@respx.mock
def test_site_respects_robots(http):
    from jobhunter.sources.discover import links_from_site

    respx.get("https://closed.example/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n"))
    links, notes = links_from_site(http, "https://closed.example")
    assert links == [] and all("robots.txt" in n for n in notes) and len(notes) == 5


def test_add_company_keeps_comments_and_rejects_duplicates(tmp_path):
    from datetime import date

    from jobhunter.config import ConfigError
    from jobhunter.services.companies import add_company
    from jobhunter.sources.companies import load_companies

    path = tmp_path / "companies.yaml"
    entry = '  - { name: "Cabify", ats: greenhouse, slug: "cabify", verified: "2026-11-30" }\n'
    path.write_text("# mi lista\ncompanies:\n  # sede en Madrid\n" + entry, encoding="utf-8")
    c = add_company("Acme S.L.", "lever", "acme", path=path, today=date(2026, 12, 1))
    assert c.verified == "2026-12-01"
    text = path.read_text(encoding="utf-8")
    assert "# mi lista" in text and "# sede en Madrid" in text
    assert [(x.name, x.ats, x.slug) for x in load_companies(path)] == [
        ("Cabify", "greenhouse", "cabify"), ("Acme S.L.", "lever", "acme")]
    assert path.with_suffix(".yaml.bak").is_file()
    with pytest.raises(ConfigError, match="ya está"):
        add_company("Acme", "lever", "ACME", path=path)
    with pytest.raises(ConfigError, match="desconocido"):
        add_company("X", "taleo", "x", path=path)


def test_source_note_and_overview(monkeypatch, tmp_path):
    from jobhunter.config import AppConfig
    from jobhunter.db.migrate import upgrade_head
    from jobhunter.db.session import make_engine, make_sessionmaker
    from jobhunter.services import jobs
    from jobhunter.sources import registry
    from jobhunter.sources.registry import KNOWN_SOURCES, source_note

    monkeypatch.setattr(registry, "_MODULES", {"x": "jobhunter.no_existe"})
    assert "pendiente de implementar" in source_note("x", {})  # módulo sin escribir
    monkeypatch.setattr(registry, "_MODULES", {})
    assert "falta clave" in source_note("adzuna", {})
    assert "ADZUNA_APP_ID" in source_note("adzuna", {"ADZUNA_APP_KEY": "x"})
    assert source_note("adzuna", {"ADZUNA_APP_ID": "a", "ADZUNA_APP_KEY": "b"}) == ""
    assert source_note("greenhouse", {}) == ""

    url = f"sqlite:///{(tmp_path / 'jh.db').as_posix()}"
    upgrade_head(url, Path(__file__).resolve().parents[1])
    monkeypatch.setattr(jobs, "_env_values", lambda: {})
    rows = jobs.sources_overview(make_sessionmaker(make_engine(url)),
                                 AppConfig())  # fmt: skip
    by_name = {r.name: r for r in rows}
    assert set(by_name) >= KNOWN_SOURCES  # también las no activadas
    assert not by_name["jobicy"].enabled and by_name["adzuna"].note
