"""EURES, Workday y Tecnoempleo. Sin red.

- eures.json y workday.json: respuestas reales recortadas (2026-12-05), sin datos de contacto.
  En eures.json la 4.ª oferta se cambió a Murcia y con empresa para probar esos caminos.
- Tecnoempleo: RSS **sintético** (la fuente está sin verificar con el feed real).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from jobhunter.pipeline.normalize import normalize
from jobhunter.sources import eures, tecnoempleo, workday
from jobhunter.sources.base import FetchContext, SourceError
from jobhunter.sources.companies import Company, load_companies
from jobhunter.sources.http import HttpClient, HttpSettings

FIX = Path(__file__).parent / "fixtures" / "sources"
EURES = json.loads((FIX / "eures.json").read_text(encoding="utf-8"))
WD = json.loads((FIX / "workday.json").read_text(encoding="utf-8"))


@pytest.fixture
def http():
    with HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda _s: None) as client:
        yield client


# --------------------------------------------------------------------------- EURES


def test_eures_parse_location_company_and_url() -> None:
    jobs = eures.parse(EURES, "programador")
    assert len(jobs) == 4 and all(j.source == "eures" and j.country_code == "ES" for j in jobs)
    first = jobs[0]
    assert first.location == "Valencia, Comunitat Valenciana, España"
    assert first.company == "Oferta de empleo público (EURES)"
    assert first.url == eures.PORTAL_URL.format(id=first.external_id)
    assert jobs[3].location.startswith("Murcia, Región de Murcia") and jobs[3].company.startswith(
        "Ejemplo Software")
    n = normalize(first)
    assert n.in_spain and n.posted_at is not None and n.posted_at.year == 2026


def test_eures_same_title_in_two_provinces_gets_different_location() -> None:
    a, b = eures.parse(EURES)[:2]
    assert a.title == b.title and a.location != b.location


def test_eures_rejects_unexpected_payload() -> None:
    with pytest.raises(SourceError):
        eures.parse({"error": "x"})


@respx.mock
def test_eures_fetch_one_scope_per_keyword_and_isolated_errors(http) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        kw = body["keywords"][0]
        calls.append(kw["keyword"])
        assert kw["specificSearchCode"] == "TITLE" and body["locationCodes"] == ["es"]
        if kw["keyword"] == "software":
            return httpx.Response(500)
        return httpx.Response(200, json=EURES)

    respx.post(eures.SEARCH_API).mock(side_effect=handler)
    results = list(eures.EuresSource().fetch(FetchContext(http=http)))
    assert [r.scope for r in results] == list(eures.KEYWORDS)
    assert calls == list(eures.KEYWORDS)  # 4 resultados < 50: una página por palabra
    bad = next(r for r in results if r.scope == "software")
    assert bad.error and "500" in bad.error
    assert all(r.ok and len(r.jobs) == 4 and not r.complete for r in results if r is not bad)


# --------------------------------------------------------------------------- Workday


def test_workday_slug_and_ids() -> None:
    base, api, site = workday.parse_slug("amadeus.wd502/jobs")
    assert base == "https://amadeus.wd502.myworkdayjobs.com" and api == "/wday/cxs/amadeus/jobs"
    assert site == "jobs"
    assert workday.external_id("/job/Madrid/FinCrime-Specialist_R36850-1") == "R36850-1"
    with pytest.raises(SourceError):
        workday.parse_slug("amadeus")


def test_companies_yaml_accepts_workday_slug(tmp_path) -> None:
    p = tmp_path / "companies.yaml"
    p.write_text('companies:\n  - {name: "A", ats: workday, slug: "a.wd3/Site"}\n',
                 encoding="utf-8")  # fmt: skip
    assert load_companies(p)[0].slug == "a.wd3/Site"


@respx.mock
def test_workday_fetch_details_only_new_and_spain_first(http) -> None:
    base = "https://amadeus.wd502.myworkdayjobs.com/wday/cxs/amadeus/jobs"
    searches = respx.post(f"{base}/jobs").mock(return_value=httpx.Response(200, json=WD["list"]))
    valencia = WD["list"]["jobPostings"][0]["externalPath"]
    detail = respx.get(f"{base}{valencia}").mock(
        return_value=httpx.Response(200, json=WD["detail"]))
    others = respx.get(url__startswith=f"{base}/job/Taguig").mock(return_value=httpx.Response(404))
    src = workday.WorkdaySource([Company(name="Amadeus", ats="workday", slug="amadeus.wd502/jobs")])
    ctx = FetchContext(http=http, known_ids={"R28946"})
    (res,) = src.fetch(ctx)
    assert res.ok and not res.complete and searches.call_count == len(workday.QUERIES)
    # R28946 ya se conocía y R38616 (Taguig) está fuera de España: sin detalle.
    assert detail.call_count == 1 and others.call_count == 0
    by_id = {j.external_id: j for j in res.jobs}
    assert set(by_id) == {"R38609", "R38616", "R28946"}
    v = by_id["R38609"]
    assert v.description_html and v.country_code == "ES" and v.remote_hint == "Hybrid"
    assert v.location == "Valencia (FWK), Spain" and v.url.endswith("Backend-Developer_R38609")
    assert by_id["R38616"].description_html is None
    n = normalize(v)
    assert n.in_spain and n.remote_type.value == "hybrid"


# --------------------------------------------------------------------------- Tecnoempleo

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
<title>Tecnoempleo</title>
<item><title>Programador Java Junior - Ejemplo Consulting</title>
<link>https://www.tecnoempleo.com/programador-java-junior/java/rf-abc123def456</link>
<description>&lt;p&gt;Buscamos perfil junior con Java.&lt;/p&gt;</description>
<category>Murcia</category>
<pubDate>Fri, 04 Dec 2026 10:00:00 +0100</pubDate></item>
<item><title>Desarrollador/a Python</title><dc:creator>Otra Empresa</dc:creator>
<link>https://www.tecnoempleo.com/desarrollador-python/python/rf-0f0f0f0f</link></item>
<item><title></title><link>https://www.tecnoempleo.com/x</link></item>
</channel></rss>"""


def test_tecnoempleo_parse_generic_rss() -> None:
    a, b = tecnoempleo.parse(RSS)
    assert (a.title, a.company, a.external_id) == (
        "Programador Java Junior", "Ejemplo Consulting", "abc123def456")
    assert a.location == "Murcia" and a.posted_at.startswith("2026-12-04")
    assert (b.title, b.company) == ("Desarrollador/a Python", "Otra Empresa")
    with pytest.raises(SourceError):
        tecnoempleo.parse(b"<html>no es rss")


def test_tecnoempleo_is_flagged_unverified() -> None:
    from jobhunter.services.jobs import filter_sources
    from jobhunter.sources.registry import source_note

    assert source_note("tecnoempleo", {}) and source_note("infojobs", {}).startswith("descartada")

    class Cfg:
        class collection:  # noqa: N801
            enabled_sources = ["manual", "tecnoempleo", "eures", "infojobs", "nope"]

    assert filter_sources(Cfg, env={}) == ["eures", "manual"]  # type: ignore[arg-type]


def test_retire_companies_comments_line(tmp_path) -> None:
    from jobhunter.services.companies import retire_companies

    p = tmp_path / "companies.yaml"
    p.write_text(
        "companies:\n"
        '  - {name: "A", ats: greenhouse, slug: "a", verified: "2026-11-30"}\n'
        '  - {name: "AB", ats: greenhouse, slug: "ab", verified: "2026-11-30"}\n',
        encoding="utf-8",
    )
    n = retire_companies([Company(name="A", ats="greenhouse", slug="a")], path=p,
                         today=date(2026, 12, 5))  # fmt: skip
    assert n == 1
    assert [c.slug for c in load_companies(p)] == ["ab"]
    assert "# [retirada 2026-12-05: sin ofertas de tu nivel]" in p.read_text(encoding="utf-8")


def test_company_yields_proposes_only_old_companies_without_level_offers(
    sqlite_sessionmaker,
) -> None:
    from jobhunter.db.base import utcnow
    from jobhunter.db.models import Job, Seniority
    from jobhunter.services.companies import company_yields

    now = utcnow()

    def job(i: int, slug: str, seniority: Seniority, relevant: bool = True) -> Job:
        return Job(source="greenhouse", external_id=str(i), url=f"https://e.com/{i}", title="Dev",
                   company=slug, scope=slug, seniority=seniority, is_relevant=relevant,
                   first_seen_at=now, last_seen_at=now)  # fmt: skip

    with sqlite_sessionmaker() as s:
        s.add_all([job(1, "good", Seniority.JUNIOR), job(2, "bad", Seniority.SENIOR),
                   job(3, "bad", Seniority.JUNIOR, relevant=False),
                   job(4, "new", Seniority.SENIOR)])
        s.commit()
    comps = [Company(name=n, ats="greenhouse", slug=n, verified=v) for n, v in
             (("good", "2026-10-01"), ("bad", "2026-10-01"), ("new", "2026-12-01"))]
    ys = {y.company.slug: y for y in company_yields(sqlite_sessionmaker, comps, days=30,
                                                     today=date(2026, 12, 5))}  # fmt: skip
    assert ys["bad"].prune and (ys["bad"].seen, ys["bad"].relevant, ys["bad"].junior) == (2, 1, 0)
    assert not ys["good"].prune and ys["good"].junior == 1
    assert ys["new"].too_new and not ys["new"].prune


def test_suffix_delay_shares_one_clock_across_hosts() -> None:
    waits: list[float] = []
    t = [0.0]
    cfg = HttpSettings(domain_delay_s=0, domain_delays={".myworkdayjobs.com": 5.0})
    client = HttpClient(cfg, sleep=waits.append, clock=lambda: t[0])
    client._throttle("bbva.wd3.myworkdayjobs.com")
    t[0] = 1.0
    client._throttle("iberdrola.wd3.myworkdayjobs.com")  # otro host, misma plataforma
    client._throttle("example.com")  # sin regla: sin pausa
    client.close()
    assert waits == [4.0]


@respx.mock
def test_workday_failed_query_keeps_the_others(http) -> None:
    base = "https://amadeus.wd502.myworkdayjobs.com/wday/cxs/amadeus/jobs"
    answers = iter([httpx.Response(503), *(httpx.Response(200, json=WD["list"])
                                           for _ in workday.QUERIES)])  # fmt: skip
    respx.post(f"{base}/jobs").mock(side_effect=lambda _r: next(answers))
    respx.get(url__startswith=f"{base}/job/").mock(return_value=httpx.Response(404))
    src = workday.WorkdaySource([Company(name="Amadeus", ats="workday", slug="amadeus.wd502/jobs")])
    (res,) = src.fetch(FetchContext(http=http))
    assert res.ok and len(res.jobs) == 3


def test_workday_detail_only_where_it_can_be_relevant() -> None:
    assert workday.worth_detail("Madrid") and workday.worth_detail("Remote - EMEA")
    assert workday.worth_detail("2 Locations") and workday.worth_detail(None)
    assert not workday.worth_detail("Bangalore") and not workday.worth_detail("NY-MECHANICVILLE")


@respx.mock
def test_workday_429_stops_the_whole_source_without_retries() -> None:
    """Un 429 no se reintenta ni se insiste con más búsquedas, detalles u otras empresas."""
    a = "https://amadeus.wd502.myworkdayjobs.com/wday/cxs/amadeus/jobs"
    b = "https://bbva.wd3.myworkdayjobs.com/wday/cxs/bbva/BBVA"
    answers = iter([httpx.Response(200, json=WD["list"]), httpx.Response(429)])
    search_a = respx.post(f"{a}/jobs").mock(side_effect=lambda _r: next(answers))
    details = respx.get(url__startswith=f"{a}/job/").mock(
        return_value=httpx.Response(200, json=WD["detail"]))
    search_b = respx.post(f"{b}/jobs").mock(return_value=httpx.Response(200, json=WD["list"]))
    src = workday.WorkdaySource([
        Company(name="Amadeus", ats="workday", slug="amadeus.wd502/jobs"),
        Company(name="BBVA", ats="workday", slug="bbva.wd3/BBVA"),
    ])
    with HttpClient(HttpSettings(domain_delay_s=0, max_retries=3), sleep=lambda _s: None) as client:
        res_a, res_b = src.fetch(FetchContext(http=client))
    assert search_a.call_count == 2  # sin reintentos y sin la tercera búsqueda
    assert details.call_count == 0 and search_b.call_count == 0
    assert res_a.ok and len(res_a.jobs) == 3  # lo ya traído se guarda
    assert not res_b.ok and "429" in res_b.error
    # La ejecución siguiente vuelve a intentarlo.
    search_b.reset()
    respx.post(f"{a}/jobs").mock(return_value=httpx.Response(200, json=WD["list"]))
    with HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda _s: None) as client:
        list(src.fetch(FetchContext(http=client)))
    assert search_b.call_count == len(workday.QUERIES)


@respx.mock
def test_retry_statuses_can_exclude_429() -> None:
    route = respx.get("https://x.test/a").mock(return_value=httpx.Response(429))
    client = HttpClient(HttpSettings(domain_delay_s=0, max_retries=3), sleep=lambda _s: None)
    with client, pytest.raises(SourceError):
        client.get("https://x.test/a", retry_statuses=frozenset({503}))
    assert route.call_count == 1
