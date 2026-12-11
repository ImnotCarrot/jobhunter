"""InfoJobs con respuestas sintéticas construidas desde la documentación (sin claves aún)."""

import httpx
import pytest
import respx

from jobhunter.pipeline.normalize import normalize
from jobhunter.sources import infojobs
from jobhunter.sources.base import FetchContext, SourceError
from jobhunter.sources.http import HttpClient, HttpSettings


def offer(oid: str, **kw):
    return {
        "id": oid, "title": "Programador Java Junior",
        "link": f"https://www.infojobs.net/murcia/programador/of-i{oid}",
        "city": "Murcia", "province": {"id": 1, "value": "Murcia"},
        "author": {"name": "Acme SL"}, "published": "2026-12-01T09:00:00Z",
        "experienceMin": {"id": 1, "value": "No Requerida"},
        "teleworking": {"id": 2, "value": "Solo teletrabajo"}, **kw,
    }  # fmt: skip


DETAIL = {"description": "Desarrollo en Java.", "minRequirements": "DAM",
          "skillsList": [{"skill": "Java"}, {"skill": "SQL"}]}  # fmt: skip


@pytest.fixture
def http():
    c = HttpClient(HttpSettings(domain_delay_s=0, max_retries=0), sleep=lambda s: None)
    yield c
    c.close()


def test_parse_offer_maps_fields():
    job = infojobs.parse_offer(offer("a1"), DETAIL, "java")
    n = normalize(job)
    assert (n.company, n.location) == ("Acme SL", "Murcia, España")
    assert n.remote_type.value == "remote" and n.in_spain and n.posted_at
    assert "Conocimientos: Java, SQL" in n.description_text
    assert job.extra["seniority_hint"] == "entry_level"
    assert infojobs.parse_offer({"id": "x"}, None) is None


@respx.mock
def test_fetch_authenticates_and_details_only_new_offers(http, caplog):
    listing = respx.get(infojobs.LIST_API).mock(return_value=httpx.Response(
        200, json={"offers": [offer("new"), offer("old")], "totalPages": 1}))  # fmt: skip
    detail = respx.get(infojobs.DETAIL_API.format(id="new")).mock(
        return_value=httpx.Response(200, json=DETAIL))
    src = infojobs.InfoJobsSource("ID123", "SECRET456", queries=("a", "b"))
    results = list(src.fetch(FetchContext(http=http, known_ids={"old"})))
    jobs = [j for r in results for j in r.jobs]
    assert [j.external_id for j in jobs] == ["new", "old"]  # sin repetir entre consultas
    assert jobs[1].description_text is None
    assert (listing.call_count, detail.call_count) == (2, 1)
    assert listing.calls[0].request.headers["authorization"].startswith("Basic ")
    assert "SECRET456" not in caplog.text


@respx.mock
def test_offers_over_the_detail_cap_wait_for_next_run(http, monkeypatch):
    monkeypatch.setattr(infojobs, "MAX_DETAILS_PER_RUN", 1)
    respx.get(infojobs.LIST_API).mock(return_value=httpx.Response(
        200, json={"offers": [offer("a"), offer("b")], "totalPages": 1}))  # fmt: skip
    url = infojobs.DETAIL_API.format(id="a")
    respx.get(url).mock(return_value=httpx.Response(200, json=DETAIL))
    src = infojobs.InfoJobsSource("i", "s", queries=("q",))
    res = next(iter(src.fetch(FetchContext(http=http))))
    assert [j.external_id for j in res.jobs] == ["a"]


@respx.mock
def test_bad_credentials_are_reported_per_query(http):
    respx.get(infojobs.LIST_API).mock(return_value=httpx.Response(401))
    res = list(infojobs.InfoJobsSource("i", "s", queries=("a", "b")).fetch(FetchContext(http=http)))
    assert [r.ok for r in res] == [False, False] and "401" in res[0].error


def test_from_env_requires_keys(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("JOBHUNTER_HOME", str(tmp_path))
    monkeypatch.delenv("INFOJOBS_CLIENT_ID", raising=False)
    monkeypatch.delenv("INFOJOBS_CLIENT_SECRET", raising=False)
    with pytest.raises(SourceError, match="INFOJOBS_CLIENT_ID"):
        infojobs.InfoJobsSource.from_env()
