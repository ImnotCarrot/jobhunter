"""Deduplicación: URL canónica, clave de dedup y similitud difusa entre fuentes."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from rapidfuzz import fuzz

TRACKING_PARAMS = frozenset({
    "ref", "referrer", "source", "src", "gh_src", "lever-origin", "lever-source",
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "trk",
    "trackingid", "_hsenc", "_hsmi", "hsctatracking", "oga", "utm",
})  # fmt: skip

TITLE_FUZZ_MIN = 90
TEXT_FUZZ_MIN = 85
TEXT_PREFIX = 2000


def canonical_url(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return url.strip() or None
    query = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    )  # fmt: skip
    path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
    return urlunsplit((
        "https" if parts.scheme in ("http", "https") else parts.scheme,
        parts.netloc.lower().removeprefix("www."),
        path,
        urlencode(query),
        "",
    ))  # fmt: skip


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


_LEGAL = re.compile(
    r"\b(slu?|sau?|gmbh|ag|inc|llc|ltd|limited|corp|corporation|co|bv|"
    r"sas|sarl|plc|se|kg|group|grupo|technologies|technology|tech|labs|hq)\b"
)
_GENDER = re.compile(
    r"\((?:m|f|w|d|x|h|mfd|mwd|fmd|mfx|hmd|all genders?|todos los generos)"
    r"(?:\s*/\s*(?:m|f|w|d|x|h|n|nb|div))*\)"
)


def norm_company(name: str | None) -> str:
    s = _ascii(name or "")
    s = re.sub(r"\b([a-z])\.(?=[a-z]\b\.?)", r"\1", s)  # "s.l." → "sl.", "b.v." → "bv."
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = _LEGAL.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_title(title: str | None) -> str:
    s = _ascii(title or "")
    s = _GENDER.sub(" ", s)
    s = re.sub(r"\b(m|f|w|d)\s*/\s*(m|f|w|d)(\s*/\s*(m|f|w|d|x))?\b", " ", s)
    s = re.sub(r"[^a-z0-9+# ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def location_bucket(location: str | None, remote: bool) -> str:
    if remote:
        return "remote"
    s = _ascii(location or "")
    first = re.split(r"[,/;|(-]", s, maxsplit=1)[0]
    return re.sub(r"[^a-z ]+", "", first).strip()


def dedup_key(company: str, title: str, location: str | None, remote: bool) -> str:
    raw = "|".join([norm_company(company), norm_title(title), location_bucket(location, remote)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class Candidate:
    id: int
    source: str
    company: str
    title: str
    text: str


def find_fuzzy_duplicate(
    source: str, company: str, title: str, text: str, candidates: list[Candidate]
) -> tuple[Candidate, str] | None:
    """Busca la misma oferta en otra fuente: misma empresa, título y texto muy parecidos."""
    nc, nt = norm_company(company), norm_title(title)
    if not nc or not nt:
        return None
    prefix = text[:TEXT_PREFIX]
    for c in candidates:
        if c.source == source or norm_company(c.company) != nc:
            continue
        t_score = fuzz.token_set_ratio(nt, norm_title(c.title))
        if t_score < TITLE_FUZZ_MIN:
            continue
        if not prefix or not c.text:
            continue
        x_score = fuzz.ratio(prefix, c.text[:TEXT_PREFIX])
        if x_score >= TEXT_FUZZ_MIN:
            return c, f"similitud título {t_score:.0f} %, texto {x_score:.0f} %"
    return None
