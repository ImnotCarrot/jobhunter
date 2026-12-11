"""Parseo de cada fuente con respuestas reales grabadas (tests/fixtures/sources/)."""

import json
from pathlib import Path

import httpx
import pytest
import respx

from jobhunter.pipeline.normalize import normalize
from jobhunter.sources import (
    ashby,
    boards,
    greenhouse,
    lever,
    personio,
    recruitee,
    teamtailor,
    workable,
)
from jobhunter.sources import smartrecruiters as sr
from jobhunter.sources.base import FetchContext
from jobhunter.sources.companies import Company, load_companies
from jobhunter.sources.http import HttpClient, HttpSettings
from jobhunter.sources.registry import build_sources

FIX = Path(__file__).parent / "fixtures" / "sources"


def _json(name: str):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


@pytest.fixture
def http():
    c = HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda s: None)
    yield c
    c.close()


def _check(jobs, source, n):
    assert len(jobs) == n
    ids = [j.external_id for j in jobs]
    assert len(set(ids)) == n
    for j in jobs:
        assert j.source == source
        assert j.title and j.url.startswith("https://")
        nj = normalize(j)
        assert nj.posted_at is not None
        assert "<" not in nj.description_text[:500] or not nj.description_text


def test_greenhouse_parse_unescapes_html():
    res = greenhouse.parse(_json("greenhouse.json"), "cabify", "Cabify")
    _check(res.jobs, "greenhouse", 3)
    assert res.api_company_name == "Cabify"
    assert res.jobs[0].description_html.lstrip().startswith("<")  # venía como &lt;…&gt;
    assert "&lt;" not in normalize(res.jobs[0]).description_text


def test_lever_parse():
    res = lever.parse(_json("lever.json"), "lodgify", "Lodgify")
    _check(res.jobs, "lever", 3)
    assert all(j.company == "Lodgify" for j in res.jobs)
    assert res.jobs[0].remote_hint in ("remote", "hybrid", "onsite", "unspecified")


def test_ashby_parse_prefers_workplace_type():
    res = ashby.parse(_json("ashby.json"), "pleo", "Pleo")
    _check(res.jobs, "ashby", 3)
    assert res.jobs[0].remote_hint == "Hybrid"
    assert normalize(res.jobs[0]).remote_type.value == "hybrid"


def test_recruitee_parse():
    res = recruitee.parse(_json("recruitee.json"), "bunq", "bunq")
    _check(res.jobs, "recruitee", 2)
    assert res.jobs[0].remote_hint == "hybrid"
    assert res.jobs[0].extra["seniority_hint"] == "experienced"


def test_workable_parse():
    res = workable.parse(_json("workable.json"), "huggingface", "Hugging Face")
    _check(res.jobs, "workable", 2)
    assert res.api_company_name == "Hugging Face"
    assert normalize(res.jobs[0]).remote_type.value == "remote"


def test_personio_parse_xml():
    res = personio.parse((FIX / "personio.xml").read_bytes(), "ottonova", "ottonova")
    _check(res.jobs, "personio", 3)
    assert res.jobs[0].url == f"https://ottonova.jobs.personio.de/job/{res.jobs[0].external_id}"
    assert res.jobs[0].extra["seniority_hint"] == "entry-level"


def test_personio_rejects_non_feed():
    from jobhunter.sources.base import SourceError

    with pytest.raises(SourceError):
        personio.parse(b"<html><body>Not found</body></html>", "x", "x")


def test_smartrecruiters_list_plus_detail():
    lst = _json("smartrecruiters_list.json")
    det = _json("smartrecruiters_detail.json")
    first = str(lst["content"][0]["id"])
    res = sr.parse(lst["content"], {first: det}, "ServiceNow", "ServiceNow")
    assert len(res.jobs) == 2
    assert res.jobs[0].description_html and "<h3>" in res.jobs[0].description_html
    assert res.jobs[1].description_html is None  # sin detalle: se conserva la previa
    assert res.jobs[0].country_code == "ES"
    assert res.jobs[0].extra["seniority_hint"] == "mid_senior_level"


def test_remotive_parse():
    jobs = boards.parse_remotive(_json("remotive.json"))
    _check(jobs, "remotive", 3)
    assert all(normalize(j).remote_type.value == "remote" for j in jobs)


def test_arbeitnow_parse():
    jobs = boards.parse_arbeitnow(_json("arbeitnow.json"))
    _check(jobs, "arbeitnow", 3)
    assert [j.remote_hint for j in jobs] == [True, True, None]


def test_arbeitnow_promo_footer_does_not_change_hash():
    data = _json("arbeitnow.json")
    j = data["data"][0]
    base = j["description"].split("<p>Find")[0]
    variants = [
        base + '<p>Find <a href="https://www.arbeitnow.com">Jobs in Germany</a> on Arbeitnow</p>',
        base + '<p>Find more <a href="https://www.arbeitnow.com/english-speaking-jobs">English '
        "Speaking Jobs in Germany</a> on Arbeitnow</p>",
    ]
    hashes = set()
    for v in variants:
        j["description"] = v
        hashes.add(normalize(boards.parse_arbeitnow(data)[0]).content_hash)
    assert len(hashes) == 1


def test_remoteok_skips_legal_notice():
    jobs = boards.parse_remoteok(_json("remoteok.json"))
    _check(jobs, "remoteok", 2)


# --------------------------------------------------------------------------- fetch con respx


@respx.mock
def test_ats_fetch_isolates_failing_company(http):
    respx.get("https://boards-api.greenhouse.io/v1/boards/cabify/jobs").mock(
        return_value=httpx.Response(200, json=_json("greenhouse.json"))
    )
    respx.get("https://boards-api.greenhouse.io/v1/boards/nope/jobs").mock(
        return_value=httpx.Response(404, json={"status": 404})
    )
    src = greenhouse.GreenhouseSource([
        Company(name="Nope", ats="greenhouse", slug="nope"),
        Company(name="Cabify", ats="greenhouse", slug="cabify"),
        Company(name="Other", ats="lever", slug="x"),
    ])  # fmt: skip
    results = list(src.fetch(FetchContext(http=http)))
    assert [r.scope for r in results] == ["nope", "cabify"]
    assert not results[0].ok and "404" in results[0].error
    assert results[1].ok and len(results[1].jobs) == 3


@respx.mock
def test_smartrecruiters_fetch_skips_known_details(http):
    lst = _json("smartrecruiters_list.json")
    ids = [str(x["id"]) for x in lst["content"]]
    base = "https://api.smartrecruiters.com/v1/companies/ServiceNow/postings"
    respx.get(base).mock(return_value=httpx.Response(200, json=lst))
    detail = respx.get(f"{base}/{ids[1]}").mock(
        return_value=httpx.Response(200, json=_json("smartrecruiters_detail.json"))
    )
    src = sr.SmartRecruitersSource([Company(name="ServiceNow", ats="smartrecruiters",
                                            slug="ServiceNow")])  # fmt: skip
    [res] = list(src.fetch(FetchContext(http=http, known_ids={ids[0]})))
    assert res.ok and res.complete and len(res.jobs) == 2
    assert detail.call_count == 1  # solo el desconocido


@respx.mock
def test_arbeitnow_paginates_up_to_max_pages(http):
    page = _json("arbeitnow.json")
    page["links"]["next"] = "https://www.arbeitnow.com/api/job-board-api?page=2"
    route = respx.get("https://www.arbeitnow.com/api/job-board-api").mock(
        return_value=httpx.Response(200, json=page)
    )
    [res] = list(boards.ArbeitnowSource().fetch(FetchContext(http=http, max_pages=2)))
    assert route.call_count == 2
    assert len(res.jobs) == 6  # misma página dos veces: el pipeline deduplica por id


@respx.mock
def test_board_error_is_reported_not_raised(http):
    respx.get("https://remotive.com/api/remote-jobs").mock(return_value=httpx.Response(500))
    [res] = list(boards.RemotiveSource().fetch(FetchContext(http=http)))
    assert not res.ok and "500" in res.error


def test_registry_rejects_unknown_source():
    with pytest.raises(ValueError, match="desconocida"):
        build_sources(["greenhouse", "linkedin"], [])


def test_registry_skips_manual():
    names = [s.name for s in build_sources(["manual", "remotive", "lever"], [])]
    assert names == ["remotive", "lever"]


def test_companies_yaml_validation(tmp_path):
    from jobhunter.config import ConfigError

    p = tmp_path / "companies.yaml"
    p.write_text('companies:\n  - { name: "A", ats: greenhouse, slug: "a" }\n', encoding="utf-8")
    assert load_companies(p)[0].slug == "a"
    p.write_text('companies:\n  - { name: "A", ats: taleo, slug: "a" }\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="ats"):
        load_companies(p)
    assert load_companies(tmp_path / "missing.yaml") == []


# --------------------------------------------------------------------------- Fase 8: más tableros


def test_getonbrd_parse():
    from jobhunter.sources import boards_extra as bx

    jobs = bx.parse_getonbrd(_json("getonbrd.json"))
    _check(jobs, "getonbrd", 3)
    junior, semi, senior = jobs
    assert junior.extra["seniority_hint"] == "entry-level" and junior.location == "Chile"
    assert semi.extra["seniority_hint"] == "experienced"
    assert senior.extra["seniority_hint"] == "senior"
    assert normalize(junior).remote_type.value == "hybrid"
    assert junior.company and junior.url.startswith("https://www.getonbrd.com/jobs/")
    assert "<h3>" in junior.description_html


def test_jobicy_parse_maps_levels_and_requires_success():
    from jobhunter.sources import boards_extra as bx
    from jobhunter.sources.base import SourceError

    data = _json("jobicy.json")
    jobs = bx.parse_jobicy(data)
    _check(jobs, "jobicy", 3)
    assert jobs[0].extra["seniority_hint"] == "entry-level"
    assert all(normalize(j).remote_type.value == "remote" for j in jobs)
    assert "  " not in (jobs[0].location or "")
    with pytest.raises(SourceError):
        bx.parse_jobicy({"success": False})


def test_workingnomads_parse_filters_category():
    from jobhunter.sources import boards_extra as bx

    data = _json("workingnomads.json")
    data.append({**data[0], "category_name": "Marketing", "url": "https://x/job/go/1/"})
    in_dev = [j for j in data[:3] if j["category_name"] == "Development"]
    jobs = bx.parse_workingnomads(data)
    _check(jobs, "workingnomads", len(in_dev))  # el de otra categoría y el añadido se descartan
    assert len(in_dev) < 3 and jobs[0].external_id.isdigit()


def test_weworkremotely_parse_splits_company_and_title():
    from jobhunter.sources import boards_extra as bx

    jobs = bx.parse_wwr((FIX / "weworkremotely.xml").read_bytes())
    assert len(jobs) == 3
    j = jobs[0]
    assert j.company == "Sezzle" and j.title.startswith("Senior Data Engineer")
    assert j.location == "EMEA Only" and j.posted_at
    assert "<p>" in normalize(j).description_text or normalize(j).description_text


@respx.mock
def test_extra_boards_fetch_isolates_scope_errors(http):
    from jobhunter.sources import boards_extra as bx

    respx.get(bx.JOBICY_API, params={"geo": "spain", "count": "100", "industry": "dev"}) \
        .mock(return_value=httpx.Response(200, json=_json("jobicy.json")))
    respx.get(bx.JOBICY_API, params={"geo": "anywhere", "count": "100", "industry": "dev"}) \
        .mock(return_value=httpx.Response(500))
    res = list(bx.JobicySource().fetch(FetchContext(http)))
    assert [r.scope for r in res] == ["spain", "anywhere"]
    assert res[0].ok and len(res[0].jobs) == 3
    assert not res[1].ok


def test_registry_knows_new_boards():
    srcs = build_sources(["getonbrd", "jobicy", "workingnomads", "weworkremotely"], [])
    assert [s.name for s in srcs] == ["getonbrd", "jobicy", "workingnomads", "weworkremotely"]


# --------------------------------------------------------------------------- Adzuna


def test_adzuna_parse_maps_fields():
    from jobhunter.sources.adzuna import parse_adzuna

    jobs = parse_adzuna(_json("adzuna.json"), "desarrollador junior")
    _check(jobs, "adzuna", 4)
    assert all(j.url.startswith("https://www.adzuna.es/details/") for j in jobs)
    assert jobs[0].location.startswith("España, ") and jobs[0].scope == "desarrollador junior"
    assert jobs[0].description_text and jobs[0].extra["truncated_description"] is True
    assert parse_adzuna({"results": [{"id": 1}]}) == []  # sin título: se ignora


@respx.mock
def test_adzuna_fetch_sends_keys_and_isolates_failures(caplog):
    from jobhunter.sources.adzuna import AdzunaSource

    route = respx.get("https://api.adzuna.com/v1/api/jobs/es/search/1").mock(
        side_effect=[httpx.Response(200, json=_json("adzuna.json")), httpx.Response(500)]
    )
    src = AdzunaSource("ID123", "KEY456", queries=("a", "b"))
    http = HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda s: None)
    ctx = FetchContext(http=http)
    res = list(src.fetch(ctx))
    assert [r.scope for r in res] == ["a", "b"]
    assert res[0].ok and len(res[0].jobs) == 4 and not res[0].complete
    assert not res[1].ok and "KEY456" not in (res[1].error or "")  # la clave no sale en errores
    assert route.calls[0].request.url.params["app_key"] == "KEY456"
    assert "KEY456" not in caplog.text


def test_adzuna_from_env_requires_keys(monkeypatch, tmp_path):
    from jobhunter.sources.adzuna import AdzunaSource
    from jobhunter.sources.base import SourceError

    monkeypatch.setenv("JOBHUNTER_HOME", str(tmp_path))
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    with pytest.raises(SourceError, match="ADZUNA_APP_ID"):
        AdzunaSource.from_env()
    monkeypatch.setenv("ADZUNA_APP_ID", "a")
    monkeypatch.setenv("ADZUNA_APP_KEY", "b")
    assert AdzunaSource.from_env().name == "adzuna"


def test_teamtailor_parse_rss():
    res = teamtailor.parse((FIX / "teamtailor.rss").read_bytes(), "seedtag", "Seedtag")
    _check(res.jobs, "teamtailor", 2)
    assert res.api_company_name == "Seedtag"
    first = res.jobs[0]
    assert "Madrid, Spain" in first.location
    assert first.country_code is None  # varios países
    assert normalize(first).remote_type.value == "remote"
    assert "services" in normalize(first).description_text


def test_teamtailor_rejects_non_feed():
    with pytest.raises(Exception, match="Teamtailor"):
        teamtailor.parse(b"<html><body>Not found</body></html>", "x", "x")


@respx.mock
def test_teamtailor_paginates_until_short_page(http):
    def page(start, n):
        items = "".join(
            f"<item><title>Dev {i}</title><link>https://x.teamtailor.com/jobs/{i}</link>"
            f"<guid>g{i}</guid></item>" for i in range(start, start + n))
        return httpx.Response(200, text=f"<rss><channel><title>X</title>{items}</channel></rss>")

    route = respx.get(url__startswith="https://x.teamtailor.com/jobs.rss").mock(
        side_effect=[page(0, 100), page(100, 3)])
    res = teamtailor.TeamtailorSource([]).fetch_company(http, "x", "X")
    assert (len(res.jobs), res.complete, route.call_count) == (103, True, 2)
    assert route.calls[1].request.url.params["offset"] == "100"
