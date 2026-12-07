"""RawJob → NormalizedJob: texto limpio, ubicación, modalidad, fecha y hash de contenido."""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

from jobhunter.db.models import RemoteType
from jobhunter.sources.base import RawJob

# --------------------------------------------------------------------------- HTML → texto

_BLOCK_TAGS = frozenset({
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table",
    "section", "article", "header", "footer", "blockquote", "pre", "hr", "dd", "dt",
})  # fmt: skip
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "svg", "head"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n• ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


# Empieza por una etiqueta escapada: todo el HTML viene escapado.
_ESCAPED_HTML_RE = re.compile(r"\s*&lt;[a-z][a-z0-9]*(?=\s|/|&gt;)", re.I)


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    # Greenhouse, Arbeitnow (a veces) y otros envían el HTML escapado: "&lt;p&gt;". Se
    # desescapa una vez más si no parece HTML todavía o si empieza escapado (Arbeitnow
    # mezcla el cuerpo escapado con un pie en HTML real).
    if ("<" not in raw and "&lt;" in raw) or _ESCAPED_HTML_RE.match(raw):
        raw = html.unescape(raw)
    # Una etiqueta sin cerrar al final (HTML truncado) saldría como texto.
    raw = re.sub(r"<[^>]*$", "", raw)
    p = _TextExtractor()
    p.feed(raw)
    p.close()
    return clean_text("".join(p.parts))


# Clave de seguimiento que Jobleads pone al final de la oferta («#J-18808-Ljbffr»). En el recorte
# de Adzuna llega a veces sin «#» o cortada («J-188…»).
TRACKING_KEY_RE = re.compile(r"[ \t]*(?<![\w-])#?J-(?:\d+-Ljbffr\b|1[\dLjbf-]*(?:…|\.\.\.))", re.I)


def has_tracking_key(text: str | None) -> bool:
    return bool(text and TRACKING_KEY_RE.search(text))


def strip_tracking_keys(text: str) -> str:
    return TRACKING_KEY_RE.sub("", text)


def clean_text(text: str) -> str:
    text = strip_tracking_keys(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    text = re.sub(r"[ \t\f\v​]+", " ", text)
    lines = [ln.strip() for ln in text.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln in ("", "•"):
            if out and out[-1] != "":
                out.append("")
            continue
        out.append(ln)
    return "\n".join(out).strip()


# --------------------------------------------------------------------------- recortes

ADZUNA_SNIPPET_CHARS = 500


def is_truncated(source: str, text: str | None, meta: dict[str, Any] | None) -> bool:
    """¿Falta parte de la descripción?

    Adzuna marca todo, pero solo recorta a 500 caracteres: lo más corto que no acaba en puntos
    suspensivos está entero (al limpiar espacios, un recorte puede quedar por debajo de 500).
    Si se ve la clave de seguimiento, aunque sea cortada, ya se había llegado al final.
    Las ofertas de alertas de correo están recortadas hasta que las completo.
    """
    text = (text or "").rstrip()
    meta = meta or {}
    if not text:
        return True
    if meta.get("completed_description"):
        return False
    # Alertas de correo: solo título, empresa y enlace (también las guardadas antes de marcarlas).
    if not (meta.get("truncated_description") or meta.get("via") == "email-alert"):
        return False
    if meta.get("whole_description") or has_tracking_key(text):
        return False
    if source == "adzuna":
        return len(text) >= ADZUNA_SNIPPET_CHARS or text.endswith(("…", "..."))
    return True


# --------------------------------------------------------------------------- ubicación / modalidad

SPAIN_CITIES = (
    "madrid", "barcelona", "valencia", "sevilla", "seville", "málaga", "malaga", "bilbao",
    "zaragoza", "alicante", "murcia", "palma", "las palmas", "granada", "a coruña",
    "coruña", "vigo", "valladolid", "córdoba", "cordoba", "san sebastián", "donostia",
    "pamplona", "santander", "oviedo", "gijón", "salamanca", "cádiz", "cadiz", "tenerife",
    "castellón", "tarragona", "girona", "lleida", "almería", "almeria", "badajoz",
    "cataluña", "catalonia", "andalucía", "andalusia", "comunidad de madrid", "basque",
    "país vasco", "galicia", "asturias", "canarias", "canary islands", "toledo", "burgos",
    "león", "logroño", "huelva", "jaén", "elche", "cartagena",
)  # fmt: skip
_SPAIN_RE = re.compile(r"\b(spain|españa|espanya|espagne|spanien)\b", re.I)
_CITY_RE = re.compile(r"(?<!\w)(" + "|".join(re.escape(c) for c in SPAIN_CITIES) + r")(?!\w)", re.I)
_REMOTE_RE = re.compile(
    r"\b(remote|remoto|remota|teletrabajo|100\s*%\s*remot[oae]|work from home|wfh|fully remote|"
    r"anywhere|telecommut\w*|en remoto|trabajo a distancia)\b", re.I
)
_HYBRID_RE = re.compile(r"\b(hybrid|h[ií]brido|híbrida|hibrida|semi[- ]?presencial)\b", re.I)
_ONSITE_RE = re.compile(r"\b(on[- ]?site|onsite|presencial|in[- ]office|office[- ]based)\b", re.I)


def is_spain(location: str | None, country_code: str | None = None) -> bool:
    if country_code and country_code.strip().upper() in ("ES", "ESP"):
        return True
    if not location:
        return False
    return bool(_SPAIN_RE.search(location) or _CITY_RE.search(location))


def _hint_to_remote(hint: Any) -> RemoteType | None:
    if hint is True:
        return RemoteType.REMOTE
    if not isinstance(hint, str) or not hint.strip():
        return None
    h = hint.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if h in ("remote", "fullyremote", "remoto"):
        return RemoteType.REMOTE
    if h in ("hybrid", "hibrido", "híbrido"):
        return RemoteType.HYBRID
    if h in ("onsite", "office", "inoffice", "presencial"):
        return RemoteType.ONSITE
    return None


def detect_remote_type(
    hint: Any, title: str, location: str | None, text: str
) -> RemoteType:
    native = _hint_to_remote(hint)
    if native is not None:
        return native
    head = f"{title}\n{location or ''}"
    if _HYBRID_RE.search(head):
        return RemoteType.HYBRID
    if _REMOTE_RE.search(head):
        return RemoteType.REMOTE
    if _ONSITE_RE.search(head):
        return RemoteType.ONSITE
    # En el cuerpo, solo menciones claras al principio (evita "no remoto"/beneficios).
    body = text[:1500]
    if _HYBRID_RE.search(body):
        return RemoteType.HYBRID
    if re.search(r"\b(100\s*%\s*remot[oae]|fully remote|remote[- ]first|full remote)\b", body,
                 re.I):  # fmt: skip
        return RemoteType.REMOTE
    return RemoteType.UNKNOWN


# --------------------------------------------------------------------------- fechas


def parse_date(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, int | float) or (isinstance(value, str) and value.strip().isdigit()):
        n = float(value)
        if n > 1e11:  # milisegundos
            n /= 1000
        try:
            return datetime.fromtimestamp(n, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    s = str(value).strip()
    if s.endswith(" UTC"):
        s = s[:-4] + "+00:00"
    s = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


# --------------------------------------------------------------------------- NormalizedJob


@dataclass
class NormalizedJob:
    source: str
    external_id: str
    url: str
    title: str
    company: str
    scope: str | None
    location: str | None
    remote_type: RemoteType
    in_spain: bool
    description_text: str
    description_html: str | None
    posted_at: datetime | None
    content_hash: str
    country_code: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def from_stored(job: Any) -> NormalizedJob:
    """NormalizedJob a partir de una fila `jobs` (para reclasificar sin descargar)."""
    meta = dict(job.source_meta or {})
    cc = meta.get("country_code")
    return NormalizedJob(
        source=job.source,
        external_id=job.external_id,
        url=job.url,
        title=job.title,
        company=job.company,
        scope=job.scope,
        location=job.location,
        remote_type=job.remote_type,
        in_spain=is_spain(job.location, cc),
        description_text=job.description_text or "",
        description_html=job.description_html,
        posted_at=job.posted_at,
        content_hash=job.content_hash or "",
        country_code=cc,
        extra=meta,
    )


def content_hash(title: str, company: str, location: str | None, text: str) -> str:
    return hashlib.sha256(
        "\x1f".join([title, company, location or "", text]).encode("utf-8")
    ).hexdigest()


def _squash(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(s or "")).strip()


def normalize(raw: RawJob) -> NormalizedJob:
    title = _squash(raw.title)
    company = _squash(raw.company)
    location = _squash(raw.location) or None
    text = html_to_text(raw.description_html) if raw.description_html else clean_text(
        raw.description_text or "")  # fmt: skip
    remote = detect_remote_type(raw.remote_hint, title, location, text)
    extra = dict(raw.extra)
    if has_tracking_key(raw.description_html or raw.description_text):
        extra["whole_description"] = True
    digest = content_hash(title, company, location, text)
    return NormalizedJob(
        source=raw.source,
        external_id=str(raw.external_id),
        url=raw.url.strip(),
        title=title,
        company=company,
        scope=raw.scope,
        location=location[:255] if location else None,
        remote_type=remote,
        in_spain=is_spain(location, raw.country_code),
        description_text=text,
        description_html=raw.description_html,
        posted_at=parse_date(raw.posted_at),
        content_hash=digest,
        country_code=(raw.country_code or "").upper() or None,
        extra=extra,
    )
