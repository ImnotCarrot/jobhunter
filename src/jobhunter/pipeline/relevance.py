"""¿Encaja la oferta con mi perfil (rol y ubicación)? Solo marca; no descarta nada."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from jobhunter.config import Search
from jobhunter.db.models import RemoteType
from jobhunter.pipeline.normalize import NormalizedJob, is_spain

# Vocabulario de puestos de desarrollo, además de `search.roles_include`.
DEV_TITLE_WORDS = (
    "developer", "desarrollador", "desarrolladora", "programador", "programadora",
    "programmer", "software", "backend", "back-end", "back end", "frontend", "front-end",
    "front end", "full stack", "full-stack", "fullstack", "web", "mobile", "android", "ios",
    "devops", "sre", "site reliability", "qa", "quality assurance", "tester", "testing",
    "test automation", "automation engineer", "data engineer", "data analyst",
    "data scientist", "machine learning", "ml engineer", "ai engineer", "cloud engineer",
    "platform engineer", "infrastructure engineer", "python", "java", "javascript",
    "typescript", "react", "angular", "vue", "node", ".net", "c#", "php", "golang",
    "ruby", "kotlin", "swift", "flutter", "sql", "ingeniero de software",
    "ingeniera de software", "ingeniero informatico", "informatica", "entwickler",
    "softwareentwickler", "integration engineer", "game developer", "embedded",
)  # fmt: skip

REMOTE_OK_MARKERS = re.compile(
    r"\b(europe|european|eu|emea|cet|cest|worldwide|anywhere|global|international|"
    r"europa|remote)\b", re.I
)  # fmt: skip


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


def _contains_word(haystack: str, needle: str) -> bool:
    n = re.escape(_fold(needle).strip())
    return bool(re.search(rf"(?<![a-z0-9]){n}(?![a-z0-9])", haystack))


@dataclass
class Relevance:
    relevant: bool
    reason: str


def role_match(title: str, search: Search) -> str | None:
    t = _fold(title)
    for w in [*search.roles_include, *DEV_TITLE_WORDS]:
        if w and _contains_word(t, w):
            return w
    return None


def location_ok(job: NormalizedJob, search: Search) -> tuple[bool, str]:
    loc = job.location or ""
    countries = {c.upper() for c in search.locations.remote_countries}
    cities = [_fold(c) for c in search.locations.onsite_cities]
    modes = set(search.work_modes_ok)

    if job.remote_type is RemoteType.REMOTE:
        if "remote" not in modes:
            return False, "remoto no está en work_modes_ok"
        if not loc:
            return True, "remoto sin restricción de ubicación"
        if "ES" in countries and job.in_spain:
            return True, "remoto desde España"
        if REMOTE_OK_MARKERS.search(loc) and not re.search(
            r"\b(us|usa|u\.s\.|united states|canada|uk only|latam|americas?|apac|asia)\b"
            r"(?! ?/? ?(europe|emea))", loc, re.I
        ):
            return True, f"remoto compatible («{loc}»)"
        if job.in_spain:
            return True, "remoto con ubicación en España"
        return False, f"remoto restringido a «{loc}»"

    if not loc:
        return True, "ubicación desconocida"
    if not job.in_spain:
        # Ofertas híbridas/presenciales fuera de España no sirven.
        return False, f"fuera de España («{loc}»)"
    mode = job.remote_type.value
    if job.remote_type is not RemoteType.UNKNOWN and mode not in modes:
        return False, f"modalidad {mode} no está en work_modes_ok"
    if not cities:
        return True, "España"
    floc = _fold(loc)
    for c in cities:
        if _contains_word(floc, c):
            return True, f"en {c.title()}"
    if is_spain(loc) and not any(ch.isalpha() for ch in re.sub(
            r"(?i)spain|españa|espana", "", loc)):  # fmt: skip
        return True, "España (sin ciudad)"
    return False, f"España, pero fuera de onsite_cities («{loc}»)"


def assess(job: NormalizedJob, search: Search) -> Relevance:
    role = role_match(job.title, search)
    loc_ok, loc_reason = location_ok(job, search)
    if not role:
        return Relevance(False, f"título sin rol de desarrollo; {loc_reason}")
    if not loc_ok:
        return Relevance(False, f"rol «{role}»; {loc_reason}")
    return Relevance(True, f"rol «{role}»; {loc_reason}")
