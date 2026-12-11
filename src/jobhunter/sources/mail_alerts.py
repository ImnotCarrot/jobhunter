"""Alertas de empleo recibidas por email (IMAP, solo lectura).

No es una fuente de descarga: el usuario ya recibe estas ofertas en su buzón. Se lee el
correo con `SELECT readonly` y `BODY.PEEK` (no se marca nada como leído), se extraen
título, empresa, enlace y ubicación del HTML del propio mensaje y **no se abre ningún
enlace** (nada de scraping de LinkedIn, InfoJobs, etc.).

Privacidad: nada de lo leído (asunto, remitente, cuerpo, usuario) llega a los logs.
"""

from __future__ import annotations

import base64
import contextlib
import email
import gzip
import imaplib
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from email.message import Message
from email.policy import default as default_policy
from html.parser import HTMLParser
from urllib.parse import urlsplit

from jobhunter.config import MailAlertsConfig
from jobhunter.pipeline.dedup import canonical_url
from jobhunter.sources.base import RawJob, SourceError

# (sitio, regex sobre la URL, función URL → URL canónica)
_LINKEDIN = re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[\w-]*?-)?(\d{6,})", re.I)
_INFOJOBS = re.compile(r"infojobs\.net/[^?#\s]*?of-i[0-9a-f]{8,}", re.I)
_TECNOEMPLEO = re.compile(r"tecnoempleo\.com/[^?#\s]*?/rf-[0-9a-z]{8,}", re.I)
# Indeed: `jk` identifica la oferta; los enlaces patrocinados (`pagead`) pueden no traerlo.
_INDEED = re.compile(r"//(?:[\w-]+\.)*indeed\.com/(?:rc/clk|viewjob|pagead/clk)[^\s]*", re.I)
_INDEED_JK = re.compile(r"[?&]jk=([0-9a-f]{16})", re.I)
# Correos reales de Indeed (2026-12-05): todos los enlaces pasan por cts.indeed.com/v3/<gzip en
# base64> con un JSON {"u": destino, "m": {"clickType": …}}. Se descifra en local, sin abrirlo.
_INDEED_CTS = re.compile(r"//cts\.indeed\.com/v3/([A-Za-z0-9_-]{20,})", re.I)
# `jrtk` termina en el `jk` de la oferta (16 hex) en los enlaces patrocinados.
_INDEED_JRTK = re.compile(r"[?&]jrtk=[^&]*-([0-9a-f]{16})(?:&|$)", re.I)
# Tecnoempleo (correos reales): las ofertas enlazan a tracking.php?cid=<JWT>. El JWT da acceso a
# la cuenta (lo dice el propio correo): nunca se guarda; solo su campo `dest`, la URL pública.
_TECNOEMPLEO_TRACK = re.compile(r"tecnoempleo\.com/tracking\.php\?cid=([\w.-]+)", re.I)
_GLASSDOOR = re.compile(
    r"//(?:www\.)?(glassdoor\.[a-z.]+)/(?:partner/jobListing\.htm|job-listing/)\S*?"
    r"[?&](?:jobListingId|jl)=(\d+)", re.I)  # fmt: skip

NOISE = re.compile(
    r"^(ver (la )?oferta|view job|apply|aplicar|solicitud sencilla|easy apply|"
    r"inscribirme|ver m[aá]s|see more|hace \d+|\d+ (day|hour|d[ií]a|hora)|"
    r"nueva|new|promocionad[oa]|promoted|actively recruiting|"
    r"se ha publicado|be an early applicant|s[eé] de los primeros|ver empleo|"
    r"m[aá]s informaci[oó]n|coincidencia err[oó]nea|solicitud r[aá]pida)",
    re.I,
)


@dataclass
class AlertJob:
    site: str
    title: str
    company: str
    url: str
    location: str | None = None
    details: str | None = None  # p. ej. tecnologías y contrato (Tecnoempleo)


def decode_indeed_cts(href: str) -> dict | None:
    """JSON del enlace de seguimiento de Indeed (gzip + base64), o None."""
    m = _INDEED_CTS.search(href)
    if not m:
        return None
    seg = m.group(1)
    try:
        data = json.loads(gzip.decompress(base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))))
    except (ValueError, OSError, EOFError):
        return None
    return data if isinstance(data, dict) else None


def tecnoempleo_dest(href: str) -> str | None:
    """URL pública de la oferta dentro del JWT de un enlace de Tecnoempleo (sin verificar la
    firma: solo se lee `dest`), o None."""
    m = _TECNOEMPLEO_TRACK.search(href.replace("&amp;", "&"))
    if not m or m.group(1).count(".") < 2:
        return None
    payload = m.group(1).split(".")[1]
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, UnicodeDecodeError):
        return None
    dest = data.get("dest") if isinstance(data, dict) else None
    return dest if isinstance(dest, str) else None


def _indeed_job_url(target: str) -> str:
    parts = urlsplit(target)
    jk = _INDEED_JK.search(target) or _INDEED_JRTK.search(target)
    if jk:
        return f"https://{parts.netloc}/viewjob?jk={jk.group(1).lower()}"
    return canonical_url(target) or target


# --------------------------------------------------------------------------- un lector por web
# Cada lector recibe el `href` de un enlace del correo y devuelve (web, URL de la oferta) o None.

SiteUrl = tuple[str, str]


def _indeed_tracking(href: str) -> SiteUrl | None:
    """Enlace cifrado de Indeed: solo cuenta si lleva a la oferta (no al perfil, a la baja…)."""
    data = decode_indeed_cts(href)
    if data is None:
        return None
    target = str(data.get("u") or "")
    click = str((data.get("m") or {}).get("clickType") or "")
    if click == "viewjob" or (not click and _INDEED.search(target)):
        return "indeed", _indeed_job_url(target)
    return None


def _tecnoempleo_tracking(href: str) -> SiteUrl | None:
    if m := _TECNOEMPLEO.search(tecnoempleo_dest(href) or ""):
        return "tecnoempleo", "https://www." + m.group(0)
    return None


def _glassdoor(href: str) -> SiteUrl | None:
    if m := _GLASSDOOR.search(href):
        domain, job_id = m.groups()
        return "glassdoor", f"https://www.{domain}/partner/jobListing.htm?jobListingId={job_id}"
    return None


def _linkedin(href: str) -> SiteUrl | None:
    if m := _LINKEDIN.search(href):
        return "linkedin", f"https://www.linkedin.com/jobs/view/{m.group(1)}"
    return None


def _infojobs(href: str) -> SiteUrl | None:
    if m := _INFOJOBS.search(href):
        return "infojobs", canonical_url("https://" + m.group(0).split("//")[-1]) or href
    return None


def _tecnoempleo(href: str) -> SiteUrl | None:
    if m := _TECNOEMPLEO.search(href):
        return "tecnoempleo", "https://www." + m.group(0)
    return None


def _indeed(href: str) -> SiteUrl | None:
    if not _INDEED.search(href):
        return None
    if jk := _INDEED_JK.search(href):
        return "indeed", f"https://{urlsplit(href).netloc}/viewjob?jk={jk.group(1)}"
    return "indeed", canonical_url(href) or href


LINK_READERS = (_indeed_tracking, _tecnoempleo_tracking, _glassdoor, _linkedin, _infojobs,
                _tecnoempleo, _indeed)  # fmt: skip


def _site_url(href: str, extra: list[re.Pattern[str]]) -> SiteUrl | None:
    """(web, URL de la oferta) si el enlace es de una oferta, o None."""
    for reader in LINK_READERS:
        if hit := reader(href):
            return hit
    if any(pat.search(href) for pat in extra):  # patrones propios (`extra_link_patterns`)
        return "other", canonical_url(href) or href
    return None


class _Tokens(HTMLParser):
    """Secuencia de enlaces y trozos de texto visibles del HTML, en orden."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[tuple[str, str, str]] = []  # ("a", href, texto) | ("t", "", texto)
        self._href: str | None = None
        self._buf: list[str] = []
        self._skip = 0
        # Partes (bloques) del texto de cada enlace, por índice de evento: las tarjetas de
        # Glassdoor meten empresa, puesto y ubicación dentro de un mismo enlace.
        self.link_parts: dict[int, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a":
            self._flush_text()
            self._href = dict(attrs).get("href") or ""
        elif tag in ("br", "p", "div", "tr", "td", "li", "h1", "h2", "h3", "h4"):
            self._flush_text()
            if self._href is not None:
                self._buf.append(_SEP)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._href is not None:
            parts = [" ".join(p.split()) for p in "".join(self._buf).split(_SEP)]
            parts = [p for p in parts if p]
            self.link_parts[len(self.events)] = parts
            self.events.append(("a", self._href, " ".join(parts)))
            self._href, self._buf = None, []
        elif tag in ("p", "div", "tr", "td", "li", "h1", "h2", "h3", "h4"):
            self._flush_text()
            if self._href is not None:
                self._buf.append(_SEP)

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buf.append(data)

    def _flush_text(self) -> None:
        if self._href is not None:
            return  # dentro de un enlace: se acumula en su texto
        text = " ".join("".join(self._buf).split())
        self._buf = []
        if text:
            self.events.append(("t", "", text))


_SEP = "\x1f"
_RATING = re.compile(r"\s*\d(?:[.,]\d)?\s*★\s*$")


def parse_html(html: str, extra_patterns: list[str] | None = None) -> list[AlertJob]:
    """Ofertas de un email de alerta. El título es el texto del enlace de la oferta; los
    dos primeros textos siguientes (sin ruido) son empresa y ubicación."""
    extra = [re.compile(p, re.I) for p in extra_patterns or []]
    tok = _Tokens()
    tok.feed(html)
    tok.close()
    tok._flush_text()
    out: list[AlertJob] = []
    seen: set[str] = set()
    for i, (kind, href, _text) in enumerate(tok.events):
        hit = _site_url(href, extra) if kind == "a" else None
        if hit is None or hit[1] in seen:
            continue
        site, url = hit
        parts = tok.link_parts.get(i) or []
        if site == "glassdoor" and len(parts) >= 2:
            job = _glassdoor_card(parts, url)
        else:
            job = _job_from_text(tok.events, i, site, url, extra)
        if job is not None:
            seen.add(url)
            out.append(job)
    return out


def _glassdoor_card(parts: list[str], url: str) -> AlertJob:
    """Tarjeta de Glassdoor: empresa (con su nota «3.7 ★»), puesto, ubicación, salario…"""
    company = _RATING.sub("", parts[0]).strip() or "(sin empresa)"
    location = parts[2][:120] if len(parts) > 2 else None
    return AlertJob("glassdoor", parts[1][:200], company[:120], url, location)


def _job_from_text(
    events: list[tuple[str, str, str]], i: int, site: str, url: str,
    extra: list[re.Pattern[str]],
) -> AlertJob | None:  # fmt: skip
    """Título = texto del enlace; empresa y ubicación = los textos que le siguen."""
    text = events[i][2]
    title = text if text and not NOISE.match(text) else ""
    followers: list[str] = []
    for kind, href, t2 in events[i + 1 :]:
        other = _site_url(href, extra) if kind == "a" else None
        if other is not None:
            if other[1] != url:
                break  # empieza la siguiente oferta
            if not title and t2 and not NOISE.match(t2):
                title = t2  # enlace con imagen primero y el texto del título después
                followers = []  # lo anterior al título no es empresa ni ubicación
            continue  # otro enlace a la misma oferta («Más información»)
        if t2 and not NOISE.match(t2):
            followers.append(t2)
        if len(followers) >= 2:
            break
    if not title:
        return None
    company, location = _company_location(followers)
    details = None
    if len(followers) > 1 and any(sep in followers[0] for sep in _SEPS):
        details = followers[1][:300]  # «Empresa - Lugar» y después tecnologías/contrato
    return AlertJob(site, title[:200], company, url, location, details)


_SEPS = (" · ", " | ", " - ")
_NEW_BADGE = re.compile(r"\s+(?:nueva|new)$", re.I)


def _company_location(parts: list[str]) -> tuple[str, str | None]:
    if not parts:
        return "(sin empresa)", None
    first = _NEW_BADGE.sub("", parts[0])
    for sep in _SEPS:
        if sep in first:
            c, loc = first.split(sep, 1)
            return c.strip() or "(sin empresa)", loc.strip() or None
    return first[:120], (parts[1][:120] if len(parts) > 1 else None)


def to_raw_job(job: AlertJob) -> RawJob:
    """`RawJob` de la fuente Manual con una descripción mínima y determinista."""
    loc = job.location or "ubicación no indicada"
    text = (
        f"{job.title}\n{job.company} — {loc}\n"
        + (f"{job.details}\n" if job.details else "")
        + "\n"
        f"Oferta recibida en una alerta de email de {job.site}. El correo solo trae el "
        f"resumen: abre el enlace para ver la descripción completa.\n{job.url}"
    )
    location, country = job.location, None
    if job.site == "tecnoempleo":
        # Tecnoempleo solo publica ofertas de España: «100% remoto» es remoto desde España.
        country = "ES"
        if location and "españa" not in location.lower():
            location = f"{location}, España"
    return RawJob(
        source="manual",
        external_id=_hash(job.url),
        url=job.url,
        title=job.title,
        company=job.company,
        location=location,
        country_code=country,
        description_text=text,
        # El correo solo trae el resumen: la ficha ofrece completarla (y una reimportación no
        # pisa la descripción ya completada).
        extra={"via": "email-alert", "alert_site": job.site, "truncated_description": True},
    )


def _hash(value: str) -> str:
    import hashlib

    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


# --------------------------------------------------------------------------- IMAP


@dataclass
class MailScan:
    messages: int = 0
    skipped: int = 0  # remitente no permitido o sin enlaces de oferta
    jobs: list[AlertJob] = field(default_factory=list)


def _html_of(msg: Message) -> str:
    part = msg.get_body(preferencelist=("html",)) if hasattr(msg, "get_body") else None
    if part is None:
        return ""
    try:
        return part.get_content()
    except (LookupError, UnicodeDecodeError):
        return ""


def scan_mailbox(
    cfg: MailAlertsConfig,
    user: str,
    password: str,
    *,
    imap_factory: Callable[[str, int], imaplib.IMAP4] = imaplib.IMAP4_SSL,
    today: date | None = None,
) -> MailScan:
    """Lee la carpeta en solo lectura. No modifica ni marca ningún mensaje."""
    scan = MailScan()
    since = ((today or date.today()) - timedelta(days=cfg.lookback_days)).strftime("%d-%b-%Y")
    senders = [s.lower() for s in cfg.senders]
    try:
        conn = imap_factory(cfg.host, cfg.port)
    except OSError as exc:
        raise SourceError(f"No se pudo conectar al servidor IMAP ({type(exc).__name__}).") from None
    try:
        try:
            conn.login(user, password)
        except imaplib.IMAP4.error:
            raise SourceError(
                "El servidor IMAP rechazó el usuario o la contraseña. Usa una contraseña de "
                "aplicación en JOBHUNTER_IMAP_PASSWORD."
            ) from None
        status, _ = conn.select(f'"{cfg.folder}"', readonly=True)
        if status != "OK":
            raise SourceError(f"No existe la carpeta/etiqueta «{cfg.folder}» en el buzón.")
        status, data = conn.search(None, "SINCE", since)
        if status != "OK":
            raise SourceError("La búsqueda IMAP falló.")
        ids = (data[0] or b"").split()[-cfg.max_messages:]
        for mid in reversed(ids):  # más recientes primero
            status, parts = conn.fetch(mid, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
            if status != "OK" or raw is None:
                scan.skipped += 1
                continue
            msg = email.message_from_bytes(raw, policy=default_policy)
            scan.messages += 1
            sender = str(msg.get("From", "")).lower()
            if senders and not any(s in sender for s in senders):
                scan.skipped += 1
                continue
            jobs = parse_html(_html_of(msg), cfg.extra_link_patterns)
            if not jobs:
                scan.skipped += 1
            scan.jobs.extend(jobs)
    finally:
        with contextlib.suppress(Exception):
            conn.logout()
    return scan


def unique_jobs(jobs: list[AlertJob]) -> Iterator[AlertJob]:
    seen: set[str] = set()
    for j in jobs:
        if j.url not in seen:
            seen.add(j.url)
            yield j
