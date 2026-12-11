"""Servicio de recolección: idempotencia, fallos aislados, desaparecidas, duplicados."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from jobhunter.config import AppConfig, CollectionConfig, Locations, Search
from jobhunter.db.models import Job, Run, Seniority
from jobhunter.pipeline.collect import Collector
from jobhunter.sources.base import RawJob, ScopeResult
from jobhunter.sources.http import HttpClient, HttpSettings

DESC = "<p>Buscamos programador junior para nuestro equipo de pagos. Python, Django y SQL.</p>" * 3


def raw(i, source="greenhouse", scope="acme", company="Acme", title=None, **kw):
    return RawJob(
        source=source, external_id=str(i), url=f"https://{source}.example.com/acme/{i}",
        title=title or f"Junior Backend Developer {i}", company=company, scope=scope,
        location=kw.pop("location", "Madrid, Spain"),
        description_html=kw.pop("description_html", DESC.replace("pagos", f"pagos {i}")),
        posted_at="2026-11-20T10:00:00Z", **kw,
    )  # fmt: skip


class FakeSource:
    def __init__(self, name, batches, complete_listing=True):
        self.name = name
        self.complete_listing = complete_listing
        self.batches = list(batches)  # una lista de ScopeResult por ejecución
        self.calls = 0

    def fetch(self, ctx):
        self.calls += 1
        item = self.batches.pop(0) if len(self.batches) > 1 else self.batches[0]
        if isinstance(item, Exception):
            raise item
        yield from item


class Clock:
    def __init__(self):
        self.t = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def http():
    c = HttpClient(HttpSettings(max_retries=0),
                   transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    yield c
    c.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def collector(sqlite_sessionmaker, clock):
    coll = CollectionConfig(deactivate_after_missing_runs=2, min_interval_minutes={"remotive": 360})
    cfg = AppConfig(collection=coll)
    locs = Locations(remote_countries=["ES"], onsite_cities=["Madrid"])
    search = Search(roles_include=["developer"], max_years_required=1, locations=locs)
    return Collector(sqlite_sessionmaker, cfg, search, now=clock)


def count(sf, *where):
    with sf() as s:
        return s.scalar(select(func.count()).select_from(Job).where(*where))


def test_second_run_creates_nothing(collector, sqlite_sessionmaker, http, clock):
    batch = [ScopeResult("acme", [raw(1), raw(2), raw(3)])]
    src = FakeSource("greenhouse", [batch])
    [r1] = collector.run([src], http)
    assert r1.status == "ok"
    assert r1.stats["fetched"] == 3 and r1.stats["new"] == 3 and r1.stats["junior"] == 3
    clock.advance(hours=6)
    [r2] = collector.run([src], http)
    assert r2.stats.get("new", 0) == 0 and r2.stats.get("duplicate", 0) == 0
    assert r2.stats["unchanged"] == 3
    assert count(sqlite_sessionmaker) == 3
    with sqlite_sessionmaker() as s:
        j = s.scalars(select(Job)).first()
        assert j.first_seen_at < j.last_seen_at
        assert s.scalar(select(func.count()).select_from(Run)) == 2


def test_failing_source_does_not_stop_others(collector, sqlite_sessionmaker, http):
    broken = FakeSource("lever", [RuntimeError("API caída")])
    partial = FakeSource("ashby", [[ScopeResult("x", error="HTTP 404"),
                                    ScopeResult("acme", [raw(9, source="ashby")])]])  # fmt: skip
    ok = FakeSource("greenhouse", [[ScopeResult("acme", [raw(1)])]])
    res = {r.source: r for r in collector.run([broken, partial, ok], http)}
    assert res["lever"].status == "failed" and "API caída" in res["lever"].errors[0]["error"]
    assert res["ashby"].status == "partial" and res["ashby"].stats["new"] == 1
    assert res["greenhouse"].status == "ok"
    with sqlite_sessionmaker() as s:
        runs = {r.source: r for r in s.scalars(select(Run))}
        assert runs["lever"].status == "failed" and runs["lever"].errors
        assert runs["ashby"].errors == [{"scope": "x", "error": "HTTP 404"}]


def test_bad_job_is_recorded_and_rest_saved(collector, sqlite_sessionmaker, http):
    bad = raw(2)
    bad.url = ""
    src = FakeSource("greenhouse", [[ScopeResult("acme", [raw(1), bad, raw(3)])]])
    [r] = collector.run([src], http)
    assert r.stats["new"] == 2 and r.stats["job_errors"] == 1
    assert r.errors[0]["job"] == "2"
    assert count(sqlite_sessionmaker) == 2


def test_disappeared_job_deactivated_after_n_runs(collector, sqlite_sessionmaker, http, clock):
    full = [ScopeResult("acme", [raw(1), raw(2)])]
    without_2 = [ScopeResult("acme", [raw(1)])]
    src = FakeSource("greenhouse", [full, without_2, without_2, full])
    collector.run([src], http)
    clock.advance(hours=6)
    [r] = collector.run([src], http)
    assert r.stats.get("deactivated", 0) == 0  # 1 ausencia < 2
    clock.advance(hours=6)
    [r] = collector.run([src], http)
    assert r.stats["deactivated"] == 1
    assert count(sqlite_sessionmaker, Job.is_active.is_(False)) == 1
    clock.advance(hours=6)
    [r] = collector.run([src], http)  # vuelve a aparecer
    assert r.stats["reactivated"] == 1 and r.stats.get("new", 0) == 0
    assert count(sqlite_sessionmaker, Job.is_active.is_(True)) == 2


def test_failed_scope_does_not_count_as_missing(collector, sqlite_sessionmaker, http, clock):
    ok = [ScopeResult("acme", [raw(1)]), ScopeResult("beta", [raw(5, scope="beta")])]
    beta_down = [ScopeResult("acme", [raw(1)]), ScopeResult("beta", error="timeout")]
    src = FakeSource("greenhouse", [ok, beta_down, beta_down, beta_down])
    for _ in range(4):
        collector.run([src], http)
        clock.advance(hours=6)
    assert count(sqlite_sessionmaker, Job.is_active.is_(True)) == 2


def test_incomplete_scope_does_not_count_as_missing(collector, sqlite_sessionmaker, http, clock):
    full = [ScopeResult("acme", [raw(1), raw(2)])]
    capped = [ScopeResult("acme", [raw(1)], complete=False)]
    src = FakeSource("smartrecruiters", [full, capped, capped, capped])
    for _ in range(4):
        collector.run([src], http)
        clock.advance(hours=6)
    assert count(sqlite_sessionmaker, Job.is_active.is_(True)) == 2


def test_paginated_source_expires_by_age(collector, sqlite_sessionmaker, http, clock):
    src = FakeSource("arbeitnow", [[ScopeResult("all", [raw(1, source="arbeitnow"),
                                                        raw(2, source="arbeitnow")])],
                                   [ScopeResult("all", [raw(1, source="arbeitnow")])]],
                     complete_listing=False)  # fmt: skip
    collector.run([src], http)
    for _ in range(3):
        clock.advance(days=11)
        collector.run([src], http)
    with sqlite_sessionmaker() as s:
        states = dict(s.execute(select(Job.external_id, Job.is_active)).all())
    assert states == {"1": True, "2": False}


def test_min_interval_skips_source(collector, sqlite_sessionmaker, http, clock):
    src = FakeSource("remotive", [[ScopeResult("software-dev", [raw(1, source="remotive")])]],
                     complete_listing=True)  # fmt: skip
    [r1] = collector.run([src], http)
    clock.advance(hours=2)
    [r2] = collector.run([src], http)
    assert r1.status == "ok" and r2.status == "skipped" and "360" in r2.note
    assert src.calls == 1
    clock.advance(hours=5)
    [r3] = collector.run([src], http)
    assert r3.status == "ok" and src.calls == 2


def test_same_offer_in_two_sources_is_marked_duplicate(collector, sqlite_sessionmaker, http):
    first = raw(1, title="Junior Backend Developer")
    gh = FakeSource("greenhouse", [[ScopeResult("acme", [first])]])
    other = raw(77, source="remotive", scope="software-dev", company="ACME S.L.",
                title="Junior Backend Developer (m/f/d)")  # fmt: skip
    other.url = "https://remotive.com/remote-jobs/77?utm_source=x"
    rm = FakeSource("remotive", [[ScopeResult("software-dev", [other])]])
    collector.run([gh, rm], http)
    with sqlite_sessionmaker() as s:
        dup = s.scalars(select(Job).where(Job.source == "remotive")).one()
        orig = s.scalars(select(Job).where(Job.source == "greenhouse")).one()
        assert dup.duplicate_of_id == orig.id


def test_url_only_dedup_keeps_same_title_offers_apart(collector, sqlite_sessionmaker, http):
    # EURES: oficinas públicas sin empresa; mismo título genérico = ofertas distintas.
    a, b = (raw(i, source="eures", scope="programador", company="Oferta pública",
                title="ANALISTAS-PROGRAMADORES", description_html=DESC,
                extra={"dedup": "url_only"}) for i in (1, 2))  # fmt: skip
    collector.run([FakeSource("eures", [[ScopeResult("programador", [a, b])]], False)], http)
    with sqlite_sessionmaker() as s:
        jobs = s.scalars(select(Job).where(Job.source == "eures")).all()
        assert len(jobs) == 2 and all(j.duplicate_of_id is None for j in jobs)


def test_fuzzy_duplicate_with_different_title_wording(collector, sqlite_sessionmaker, http):
    first = raw(1, title="Junior Backend Engineer")
    gh = FakeSource("greenhouse", [[ScopeResult("acme", [first])]])
    # Misma oferta: ciudad distinta en el texto de ubicación y título algo distinto.
    r = raw(1, source="lever", scope="acme", title="Junior Backend Engineer - Payments",
            location="Remote")  # fmt: skip
    lv = FakeSource("lever", [[ScopeResult("acme", [r])]])
    [_, res] = collector.run([gh, lv], http)
    assert res.stats.get("duplicate") == 1


def test_deactivating_original_promotes_duplicate(collector, sqlite_sessionmaker, http, clock):
    a = FakeSource("greenhouse", [[ScopeResult("acme", [raw(1)])], [ScopeResult("acme", [])]])
    b = FakeSource("lever", [[ScopeResult("acme", [raw(1, source="lever")])]])
    collector.run([a, b], http)
    for _ in range(2):
        clock.advance(hours=6)
        collector.run([a, b], http)
    with sqlite_sessionmaker() as s:
        lv = s.scalars(select(Job).where(Job.source == "lever")).one()
        assert lv.is_active and lv.duplicate_of_id is None


def test_missing_description_keeps_previous(collector, sqlite_sessionmaker, http, clock):
    first = raw(1, source="smartrecruiters")
    second = raw(1, source="smartrecruiters", description_html=None)
    src = FakeSource("smartrecruiters", [[ScopeResult("acme", [first])],
                                         [ScopeResult("acme", [second])]])  # fmt: skip
    collector.run([src], http)
    clock.advance(hours=6)
    [r] = collector.run([src], http)
    assert r.stats.get("updated", 0) == 0
    with sqlite_sessionmaker() as s:
        assert "Python" in s.scalars(select(Job)).one().description_text


def test_changed_content_reclassifies(collector, sqlite_sessionmaker, http, clock):
    v1 = raw(1, title="Backend Developer", description_html="<p>Python y Django.</p>")
    v2 = raw(1, title="Backend Developer",
             description_html="<p>Python y Django. Requisitos: 5+ años de experiencia.</p>")
    src = FakeSource("greenhouse", [[ScopeResult("acme", [v1])], [ScopeResult("acme", [v2])]])
    collector.run([src], http)
    clock.advance(hours=6)
    [r] = collector.run([src], http)
    assert r.stats["updated"] == 1
    with sqlite_sessionmaker() as s:
        j = s.scalars(select(Job)).one()
        assert j.seniority is Seniority.SENIOR and "5" in j.seniority_reason


def test_relevance_flag(collector, sqlite_sessionmaker, http):
    jobs = [
        raw(1, title="Junior Java Developer", location="Madrid"),
        raw(2, title="Account Executive", location="Madrid"),
        raw(3, title="Junior Developer", location="Bogotá"),
        raw(4, title="Junior Developer", location="Sevilla"),  # no está en onsite_cities
        raw(5, title="Junior Developer", location="Remote - Europe", remote_hint="remote"),
        raw(6, title="Junior Developer", location="Remote - US only", remote_hint="remote"),
        raw(7, title="Junior Developer", location="Remote, United Kingdom", remote_hint="remote"),
        raw(8, title="Junior Developer", location="Remote", remote_hint="remote"),
        raw(9, title="Junior Developer", location="Anywhere in France", remote_hint="remote"),
        raw(10, title="Business Developer", location="Madrid"),
        raw(11, title="Junior Developer", location="Remote Spain", remote_hint="remote"),
    ]
    collector.run([FakeSource("greenhouse", [[ScopeResult("acme", jobs)]])], http)
    with sqlite_sessionmaker() as s:
        rel = dict(s.execute(select(Job.external_id, Job.is_relevant)).all())
    assert rel == {
        "1": True, "2": False, "3": False, "4": False, "5": True, "6": False, "7": False,
        "8": True, "9": False, "10": False, "11": True,
    }  # fmt: skip


def test_reclassify_uses_current_profile_and_stored_meta(
    collector, sqlite_sessionmaker, http
):
    jobs = [
        raw(1, title="Backend Developer", location="Sevilla", description_html="<p>Java</p>"),
        raw(2, title="Platform Developer", description_html="<p>Go</p>",
            extra={"seniority_hint": "entry-level"}),
    ]  # fmt: skip
    collector.run([FakeSource("personio", [[ScopeResult("acme", jobs)]])], http)
    with sqlite_sessionmaker() as s:
        before = {j.external_id: (j.seniority, j.is_relevant) for j in s.scalars(select(Job))}
    assert before["1"] == (Seniority.UNKNOWN, False)  # Sevilla no está en onsite_cities
    assert before["2"][0] is Seniority.UNKNOWN  # la pista del ATS no cuenta

    collector.search.locations.onsite_cities.append("Sevilla")
    changes = collector.reclassify_all()
    assert changes["total"] == 2 and changes["relevance"] == 1 and changes["seniority"] == 0
    with sqlite_sessionmaker() as s:
        after = {j.external_id: (j.seniority, j.is_relevant) for j in s.scalars(select(Job))}
    assert after["1"] == (Seniority.UNKNOWN, True)
    assert after["2"][0] is Seniority.UNKNOWN


def test_add_manual_is_idempotent(collector, sqlite_sessionmaker):
    from jobhunter.sources.manual import from_text

    text = "Desarrollador Junior Java\n\nNo se requiere experiencia. Spring Boot y SQL. " * 2
    out1 = collector.add_manual(from_text(text, company="Acme"))
    out2 = collector.add_manual(from_text(text, company="Acme"))
    assert out1.kind == "new" and out2.kind == "unchanged"
    assert out1.job.id == out2.job.id
    assert out1.job.seniority is Seniority.JUNIOR
    assert count(sqlite_sessionmaker) == 1


def test_ats_source_without_companies_is_skipped_not_ok(collector, http, sqlite_sessionmaker):
    from jobhunter.sources.greenhouse import GreenhouseSource

    res = collector.run_source(GreenhouseSource([]), http)
    assert res.status == "skipped"
    assert "companies.yaml" in res.note
    with sqlite_sessionmaker() as s:
        assert s.scalars(select(Run.status)).all() == ["skipped"]


# ------------------------------------------------------------------ limpieza (2026-12-07)


def test_stale_runs_are_closed_but_recent_ones_kept(collector, sqlite_sessionmaker, clock):
    with sqlite_sessionmaker() as s:
        s.add_all([Run(source="arbeitnow", started_at=clock() - timedelta(hours=5)),
                   Run(source="workday", started_at=clock() - timedelta(minutes=20)),
                   Run(source="lever", started_at=clock() - timedelta(days=2), status="ok")])
        s.commit()
    assert collector.close_stale_runs() == 1
    assert collector.close_stale_runs() == 0  # idempotente
    with sqlite_sessionmaker() as s:
        runs = {r.source: r for r in s.scalars(select(Run))}
    assert runs["arbeitnow"].status == "failed"
    assert "Interrumpida" in runs["arbeitnow"].errors[0]["error"]
    assert runs["workday"].status is None  # puede estar en marcha en otro proceso
    assert runs["lever"].status == "ok"


def test_disabled_sources_are_deactivated_and_come_back(collector, sqlite_sessionmaker, http):
    collector.run([FakeSource("arbeitnow", [[ScopeResult("all", [raw(1, source="arbeitnow")])]],
                              complete_listing=False)], http)  # fmt: skip
    collector.add_manual(raw(2, source="manual", scope=None))
    off = collector.deactivate_disabled_sources({"greenhouse", "manual"})
    assert off == {"arbeitnow": 1}
    assert count(sqlite_sessionmaker, Job.is_active.is_(True)) == 1  # la manual sigue
    # volver a activarla: al verla otra vez se reactiva
    collector.run([FakeSource("arbeitnow", [[ScopeResult("all", [raw(1, source="arbeitnow")])]],
                              complete_listing=False)], http)  # fmt: skip
    assert count(sqlite_sessionmaker, Job.source == "arbeitnow", Job.is_active.is_(True)) == 1


def test_housekeeping_keeps_sources_run_explicitly(sqlite_sessionmaker, monkeypatch):
    from jobhunter.services.jobs import housekeeping

    cfg = AppConfig(collection=CollectionConfig(enabled_sources=["manual", "lever"]))
    monkeypatch.setattr("jobhunter.services.jobs.load_search", Search)
    with sqlite_sessionmaker() as s:
        for i, src in enumerate(("lever", "remoteok", "teamtailor", "manual")):
            s.add(Job(source=src, external_id=str(i), url=f"https://x/{i}", title="Dev",
                      company="Co", is_active=True))
        s.commit()
    assert housekeeping(sqlite_sessionmaker, cfg, also_keep=["teamtailor"]) == {
        "stale_runs": 0, "deactivated": 1}
    with sqlite_sessionmaker() as s:
        active = set(s.scalars(select(Job.source).where(Job.is_active.is_(True))))
    assert active == {"lever", "teamtailor", "manual"}
