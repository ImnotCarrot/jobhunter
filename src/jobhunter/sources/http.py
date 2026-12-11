"""Cliente HTTP común de las fuentes.

- httpx con timeouts y User-Agent identificable.
- Reintentos con backoff exponencial + jitter (errores de red, 429, 5xx), respetando
  `Retry-After`.
- Límite de ritmo por dominio (pausa mínima entre peticiones al mismo host).
- Peticiones condicionales (ETag / If-Modified-Since): con 304 se reutiliza el cuerpo
  guardado en `http_cache`, así el pipeline ve el listado completo igualmente.
- `robots_allowed(url)` (urllib.robotparser) para cualquier página HTML.
"""

from __future__ import annotations

import json
import random
import re
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from jobhunter.config import DEFAULT_USER_AGENT
from jobhunter.log import get_logger
from jobhunter.sources.base import SourceError

log = get_logger("sources.http")

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
# Parámetros que nunca se guardan en la caché ni en los logs.
SECRET_PARAMS = frozenset({"app_id", "app_key", "api_key", "apikey", "key", "token"})
MAX_RETRY_AFTER_S = 120.0
# Jooble lleva la clave en la ruta, no en un parámetro.
SECRET_PATH = re.compile(r"^(/api/)[^/]+")


class HttpStatusError(SourceError):
    def __init__(self, status: int, url: str) -> None:
        self.status = status
        super().__init__(f"HTTP {status} en {safe_url(url)}")


def safe_url(url: str) -> str:
    """URL sin parámetros secretos (para logs, errores y clave de caché)."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in SECRET_PARAMS]  # fmt: skip
    path = parts.path
    if (parts.hostname or "").endswith("jooble.org"):
        path = SECRET_PATH.sub(r"\1***", path)
    return urlunsplit(parts._replace(path=path, query=urlencode(query)))


@dataclass
class CachedResponse:
    etag: str | None
    last_modified: str | None
    body: bytes
    content_type: str | None


class ResponseCache(Protocol):
    def get(self, key: str) -> CachedResponse | None: ...
    def put(self, key: str, entry: CachedResponse) -> None: ...


class MemoryCache:
    def __init__(self) -> None:
        self.data: dict[str, CachedResponse] = {}

    def get(self, key: str) -> CachedResponse | None:
        return self.data.get(key)

    def put(self, key: str, entry: CachedResponse) -> None:
        self.data[key] = entry


class DbCache:
    """Caché persistente en la tabla `http_cache` (cuerpo comprimido con zlib)."""

    def __init__(self, session_factory: Any) -> None:
        self.session_factory = session_factory

    def get(self, key: str) -> CachedResponse | None:
        from jobhunter.db.models import HttpCache

        with self.session_factory() as s:
            row = s.get(HttpCache, key)
            if row is None:
                return None
            return CachedResponse(
                row.etag, row.last_modified, zlib.decompress(row.body), row.content_type
            )

    def put(self, key: str, entry: CachedResponse) -> None:
        from jobhunter.db.base import utcnow
        from jobhunter.db.models import HttpCache

        with self.session_factory() as s:
            row = s.get(HttpCache, key) or HttpCache(url=key)
            row.etag = entry.etag
            row.last_modified = entry.last_modified
            row.body = zlib.compress(entry.body, 6)
            row.content_type = entry.content_type
            row.fetched_at = utcnow()
            s.add(row)
            s.commit()


@dataclass
class Response:
    url: str
    status: int
    content: bytes
    headers: httpx.Headers
    from_cache: bool = False

    @property
    def text(self) -> str:
        ctype = self.headers.get("content-type", "")
        charset = "utf-8"
        if "charset=" in ctype:
            charset = ctype.split("charset=", 1)[1].split(";")[0].strip() or "utf-8"
        try:
            return self.content.decode(charset, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.content)
        except ValueError as exc:
            raise SourceError(f"respuesta no es JSON válido ({safe_url(self.url)})") from exc


@dataclass(frozen=True)
class HttpSettings:
    """Cómo se porta el cliente con cada web: identidad, tiempos, reintentos y ritmo."""

    user_agent: str = DEFAULT_USER_AGENT
    timeout_s: float = 30.0
    connect_timeout_s: float = 5.0
    max_retries: int = 3
    domain_delay_s: float = 1.0  # pausa mínima entre dos peticiones al mismo dominio
    domain_delays: dict[str, float] = field(default_factory=dict)  # excepciones por dominio
    backoff_base_s: float = 1.0  # base de la espera creciente entre reintentos


class HttpClient:
    def __init__(
        self,
        settings: HttpSettings | None = None,
        *,
        cache: ResponseCache | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`transport`, `sleep` y `clock` se sustituyen en los tests (sin red ni esperas)."""
        cfg = settings or HttpSettings()
        self.user_agent = cfg.user_agent
        self.max_retries = cfg.max_retries
        self.domain_delay_s = cfg.domain_delay_s
        self.domain_delays = cfg.domain_delays
        self.cache = cache
        self._sleep = sleep
        self._clock = clock
        self._backoff = cfg.backoff_base_s
        self._last_hit: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self.requests_made = 0
        self._client = httpx.Client(
            headers={"User-Agent": cfg.user_agent, "Accept-Encoding": "gzip, deflate"},
            timeout=httpx.Timeout(cfg.timeout_s, connect=cfg.connect_timeout_s),
            follow_redirects=True,
            transport=transport,
        )

    # ------------------------------------------------------------------ ciclo de vida
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ ritmo
    def _delay_for(self, host: str) -> tuple[str, float]:
        """(clave de ritmo, pausa). Una clave que empieza por «.» agrupa todos los hosts con
        ese sufijo bajo un mismo reloj (Workday limita por plataforma, no por empresa)."""
        if host in self.domain_delays:
            return host, self.domain_delays[host]
        for key, delay in self.domain_delays.items():
            if key.startswith(".") and host.endswith(key):
                return key, delay
        return host, self.domain_delay_s

    def _throttle(self, host: str) -> None:
        key, delay = self._delay_for(host)
        last = self._last_hit.get(key)
        if last is not None and delay > 0:
            wait = delay - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_hit[key] = self._clock()

    def _retry_wait(self, attempt: int, resp: httpx.Response | None) -> float:
        if resp is not None:
            ra = resp.headers.get("retry-after")
            # `Retry-After: 0` (lo manda Workable) no puede significar reintentar sin pausa.
            if ra and ra.strip().isdigit() and int(ra) > 0:
                return min(float(ra.strip()), MAX_RETRY_AFTER_S)
        return min(self._backoff * (2**attempt) + random.uniform(0, self._backoff), 30.0)

    # ------------------------------------------------------------------ peticiones
    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        conditional: bool = True,
        accept_statuses: tuple[int, ...] = (),
        retry_statuses: frozenset[int] = RETRY_STATUS,
    ) -> Response:
        full = str(httpx.URL(url, params=params)) if params else url
        key = safe_url(full)
        host = urlsplit(full).hostname or ""
        hdrs = dict(headers or {})
        cached = self.cache.get(key) if (conditional and self.cache and method == "GET") else None
        if cached:
            if cached.etag:
                hdrs["If-None-Match"] = cached.etag
            if cached.last_modified:
                hdrs["If-Modified-Since"] = cached.last_modified

        attempt = 0
        while True:
            self._throttle(host)
            resp: httpx.Response | None = None
            try:
                self.requests_made += 1
                resp = self._client.request(method, full, headers=hdrs, json=json_body)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise SourceError(
                        f"error de red en {key}: {exc.__class__.__name__}"
                    ) from exc
            else:
                if resp.status_code not in retry_statuses or attempt >= self.max_retries:
                    break
            wait = self._retry_wait(attempt, resp)
            log.info("http retry", url=key, status=resp.status_code if resp else None,
                     attempt=attempt + 1, wait_s=round(wait, 2))  # fmt: skip
            self._sleep(wait)
            attempt += 1

        if resp.status_code == 304 and cached:
            log.debug("http not modified", url=key)
            return Response(full, 200, cached.body, httpx.Headers(
                {"content-type": cached.content_type or ""}), from_cache=True)  # fmt: skip
        if resp.status_code >= 400 and resp.status_code not in accept_statuses:
            raise HttpStatusError(resp.status_code, full)

        out = Response(full, resp.status_code, resp.content, resp.headers)
        if (
            self.cache is not None
            and method == "GET"
            and resp.status_code == 200
            and (resp.headers.get("etag") or resp.headers.get("last-modified"))
        ):
            self.cache.put(key, CachedResponse(
                resp.headers.get("etag"), resp.headers.get("last-modified"),
                resp.content, resp.headers.get("content-type"),
            ))  # fmt: skip
        return out

    def get(self, url: str, **kw: Any) -> Response:
        return self.request("GET", url, **kw)

    def get_json(self, url: str, **kw: Any) -> Any:
        return self.get(url, **kw).json()

    # ------------------------------------------------------------------ robots.txt
    def robots_allowed(self, url: str) -> bool:
        """True si robots.txt permite a este User-Agent leer `url`.

        Sin robots.txt (404) = permitido; 401/403 = todo prohibido (convención de
        robotparser); error de red = prohibido (ante la duda, no se lee).
        """
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp = RobotFileParser()
            try:
                r = self.get(f"{base}/robots.txt", conditional=False,
                             accept_statuses=(401, 403, 404, 410))  # fmt: skip
            except SourceError:
                self._robots[base] = None
            else:
                if r.status in (401, 403):
                    rp.disallow_all = True
                elif r.status >= 400:
                    rp.allow_all = True
                else:
                    rp.parse(r.text.splitlines())
                self._robots[base] = rp
        rp = self._robots[base]
        if rp is None:
            return False
        return rp.can_fetch(self.user_agent, url)


def build_http_client(collection_cfg: Any, session_factory: Any | None = None) -> HttpClient:
    settings = HttpSettings(
        user_agent=collection_cfg.user_agent,
        timeout_s=collection_cfg.http_timeout_s,
        max_retries=collection_cfg.http_max_retries,
        domain_delay_s=collection_cfg.domain_delay_s,
        domain_delays={
            "www.arbeitnow.com": max(2.0, collection_cfg.domain_delay_s),
            # Workable corta con 429 tras unas decenas de peticiones seguidas (2026-12-03).
            "apply.workable.com": max(5.0, collection_cfg.domain_delay_s),
            # Workday limita con 429 enseguida (a 3 s ya corta, 2026-12-05): todas sus webs.
            ".myworkdayjobs.com": max(5.0, collection_cfg.domain_delay_s),
            "europa.eu": max(2.0, collection_cfg.domain_delay_s),
        },
    )
    cache = DbCache(session_factory) if session_factory else None
    return HttpClient(settings, cache=cache)
