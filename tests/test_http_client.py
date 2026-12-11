import httpx
import pytest
import respx

from jobhunter.sources.base import SourceError
from jobhunter.sources.http import (
    HttpClient,
    HttpSettings,
    HttpStatusError,
    MemoryCache,
    safe_url,
)


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def make(clock=None, cache=None, **settings):
    clock = clock or Clock()
    settings.setdefault("domain_delay_s", 0)
    cfg = HttpSettings(backoff_base_s=0.01, **settings)
    return HttpClient(cfg, cache=cache, sleep=clock.sleep, clock=clock.now), clock


@respx.mock
def test_user_agent_is_identifiable():
    route = respx.get("https://api.example.com/x").mock(return_value=httpx.Response(200, json=[]))
    c, _ = make()
    c.get_json("https://api.example.com/x")
    assert "JobHunter" in route.calls[0].request.headers["user-agent"]


@respx.mock
def test_retry_after_on_429_then_success():
    route = respx.get("https://api.example.com/x").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(503),
        httpx.Response(200, json={"ok": True}),
    ])  # fmt: skip
    c, clock = make(max_retries=3)
    assert c.get_json("https://api.example.com/x") == {"ok": True}
    assert route.call_count == 3
    assert clock.sleeps[0] == 7  # respeta Retry-After
    assert 0 < clock.sleeps[1] < 1  # backoff


@respx.mock
def test_retry_after_zero_still_backs_off():
    respx.get("https://api.example.com/x").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(200, json={"ok": True}),
    ])  # fmt: skip
    c, clock = make(max_retries=1)
    assert c.get_json("https://api.example.com/x") == {"ok": True}
    assert clock.sleeps[0] > 0


@respx.mock
def test_gives_up_after_max_retries():
    respx.get("https://api.example.com/x").mock(return_value=httpx.Response(502))
    c, _ = make(max_retries=2)
    with pytest.raises(HttpStatusError) as exc:
        c.get("https://api.example.com/x")
    assert exc.value.status == 502


@respx.mock
def test_network_error_becomes_source_error():
    respx.get("https://api.example.com/x").mock(side_effect=httpx.ConnectError("boom"))
    c, _ = make(max_retries=1)
    with pytest.raises(SourceError, match="error de red"):
        c.get("https://api.example.com/x")


@respx.mock
def test_404_not_retried():
    route = respx.get("https://api.example.com/x").mock(return_value=httpx.Response(404))
    c, _ = make(max_retries=3)
    with pytest.raises(HttpStatusError):
        c.get("https://api.example.com/x")
    assert route.call_count == 1


@respx.mock
def test_etag_304_reuses_cached_body():
    cache = MemoryCache()
    route = respx.get("https://api.example.com/jobs").mock(side_effect=[
        httpx.Response(200, json={"n": 1}, headers={"ETag": 'W/"abc"'}),
        httpx.Response(304),
    ])  # fmt: skip
    c, _ = make(cache=cache)
    first = c.get("https://api.example.com/jobs")
    second = c.get("https://api.example.com/jobs")
    assert route.calls[1].request.headers["if-none-match"] == 'W/"abc"'
    assert second.from_cache and second.json() == first.json() == {"n": 1}


@respx.mock
def test_last_modified_sent():
    cache = MemoryCache()
    lm = "Mon, 30 Nov 2026 09:54:57 GMT"
    route = respx.get("https://api.example.com/jobs").mock(side_effect=[
        httpx.Response(200, json=[], headers={"Last-Modified": lm}),
        httpx.Response(200, json=[1]),
    ])  # fmt: skip
    c, _ = make(cache=cache)
    c.get("https://api.example.com/jobs")
    assert c.get_json("https://api.example.com/jobs") == [1]
    assert route.calls[1].request.headers["if-modified-since"] == lm


@respx.mock
def test_domain_rate_limit_waits_between_calls():
    respx.get(url__regex=r"https://a\.example\.com/.*").mock(return_value=httpx.Response(200))
    respx.get("https://b.example.com/").mock(return_value=httpx.Response(200))
    c, clock = make(domain_delay_s=1.5)
    c.get("https://a.example.com/1")
    c.get("https://b.example.com/")  # otro dominio: sin espera
    c.get("https://a.example.com/2")
    assert clock.sleeps == [] or all(s <= 1.5 for s in clock.sleeps)
    assert sum(clock.sleeps) == pytest.approx(1.5)


def test_safe_url_strips_secrets():
    u = safe_url("https://api.adzuna.com/v1/x?app_id=AAA&app_key=BBB&what=java")
    assert "AAA" not in u and "BBB" not in u and "what=java" in u


@respx.mock
def test_robots_disallow_and_404():
    respx.get("https://jobs.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
    )
    respx.get("https://open.example.com/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://closed.example.com/robots.txt").mock(return_value=httpx.Response(403))
    c, _ = make()
    assert c.robots_allowed("https://jobs.example.com/offer/1")
    assert not c.robots_allowed("https://jobs.example.com/private/2")
    assert c.robots_allowed("https://open.example.com/anything")
    assert not c.robots_allowed("https://closed.example.com/x")


@respx.mock
def test_robots_specific_agent_block():
    respx.get("https://x.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: JobHunter\nDisallow: /\n")
    )
    c, _ = make()
    assert not c.robots_allowed("https://x.example.com/job")
