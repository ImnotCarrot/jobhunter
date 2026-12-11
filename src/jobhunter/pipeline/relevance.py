"""¿Encaja la oferta con mi perfil (rol y ubicación)? Solo marca; no descarta nada."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from jobhunter.config import Search
from jobhunter.db.models import RemoteType
from jobhunter.pipeline.geo import outside_europe
from jobhunter.pipeline.normalize import NormalizedJob, is_spain

# Vocabulario de puestos de desarrollo, además de `search.roles_include`.
DEV_TITLE_WORDS = (
    "developer", "desarrollador", "desarrolladora", "programador", "programadora",
    "programmer", "software", "backend", "back-end", "back end", "frontend", "front-end",
    "front end", "full stack", "full-stack", "fullstack", "web", "mobile", "android", "ios",
    "devops", "sre", "site reliability", "qa", "quality assurance", "tester", "testing",
    "test automation", "automation engineer", "data engineer",
    "data scientist", "machine learning", "ml engineer", "ai engineer", "cloud engineer",
    "platform engineer", "infrastructure engineer", "python", "java", "javascript",
    "typescript", "react", "angular", "vue", "node", ".net", "c#", "php", "golang",
    "ruby", "kotlin", "swift", "flutter", "sql", "ingeniero de software",
    "ingeniera de software", "ingeniero informatico", "informatica", "entwickler",
    "softwareentwickler", "integration engineer", "game developer", "embedded",
    # Variantes de programador/desarrollador de software (no de tratamiento de datos).
    "dev", "coder", "software development", "desarrollo de software", "desarrollo software",
    "desarrollo web", "desarrollo de aplicaciones", "programacion de aplicaciones",
    "analista programador", "analista-programador", "ingeniero de desarrollo de software",
    "ingeniero informatico", "ingeniera informatica", "tecnico de desarrollo",
    "tecnico en desarrollo", "app developer", "aplicaciones informaticas",
)  # fmt: skip

# Títulos que contienen una palabra del vocabulario pero no son de desarrollo.
NON_DEV_TITLES = re.compile(
    r"business develop|sales develop|\bsdr\b|\bbdr\b|account (?:executive|manager)|"
    r"developer relations manager|desarrollo de negocio|desarrollador[a]? de negocio|"
    r"web (?:designer|editor|content)|marketing|"
    # «Programador» de máquinas o autómatas: no es desarrollo de software.
    r"control num[eé]rico|\bcnc\b|\bplc\b|aut[oó]matas", re.I
)

# Remoto abierto a Europa/todo el mundo ("anywhere in France" no lo es).
REMOTE_OK_MARKERS = re.compile(
    r"\b(europe|european|eu|emea|cet|cest|worldwide|global|international|europa)\b|"
    r"\banywhere\b(?!\s+in\b)", re.I
)
_REMOTE_WORDS = re.compile(
    r"\b(remote|remoto|remota|fully|full|100\s*%|work from home|wfh|teletrabajo|only|"
    r"based|first)\b|[-–,;/|()]", re.I
)  # fmt: skip


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()


def _contains_word(haystack: str, needle: str) -> bool:
    n = re.escape(_fold(needle).strip())
    return bool(re.search(rf"(?<![a-z0-9]){n}(?![a-z0-9])", haystack))


def _contains_role(haystack: str, needle: str) -> bool:
    """Como `_contains_word`, pero cada palabra admite plural: «desarrolladores»,
    «ingenieros informaticos», «developers» (EURES titula con la ocupación en plural)."""
    words = _fold(needle).split()
    if not words:
        return False
    n = r"\s+".join(rf"{re.escape(w)}(?:e?s)?" for w in words)
    return bool(re.search(rf"(?<![a-z0-9]){n}(?![a-z0-9])", haystack))


@dataclass
class Relevance:
    relevant: bool
    reason: str


def role_match(title: str, search: Search) -> str | None:
    if NON_DEV_TITLES.search(title):
        return None
    t = _fold(title)
    for w in [*search.roles_include, *DEV_TITLE_WORDS]:
        if w and _contains_role(t, w):
            return w
    return None


def location_ok(job: NormalizedJob, search: Search) -> tuple[bool, str]:
    """¿Me sirve la ubicación/modalidad de la oferta? Devuelve (sí/no, motivo legible)."""
    if search.locations.europe_only:
        out = outside_europe(
            location=job.location, country_code=job.country_code,
            title=job.title, text=job.description_text, source=job.source,
        )  # fmt: skip
        if out:
            return False, out
    if job.remote_type is RemoteType.REMOTE:
        return _remote_ok(job, search)
    return _onsite_ok(job, search)


def _remote_ok(job: NormalizedJob, search: Search) -> tuple[bool, str]:
    loc = job.location or ""
    countries = {c.upper() for c in search.locations.remote_countries}
    if "remote" not in search.work_modes_ok:
        return False, "remoto no está en work_modes_ok"
    if not loc:
        return True, "remoto sin restricción de ubicación"
    if job.in_spain and ("ES" in countries or not countries):
        return True, "remoto desde España"
    if REMOTE_OK_MARKERS.search(loc):
        return True, f"remoto compatible («{loc}»)"
    # "Remote", "Remote - Fully" … sin país: sin restricción conocida.
    if not _REMOTE_WORDS.sub(" ", loc).strip():
        return True, f"remoto sin país («{loc}»)"
    return False, f"remoto restringido a «{loc}»"


def _onsite_ok(job: NormalizedJob, search: Search) -> tuple[bool, str]:
    """Híbrida, presencial o sin modalidad: tiene que ser en España y en una de mis ciudades."""
    loc = job.location or ""
    if not loc:
        return True, "ubicación desconocida"
    if not job.in_spain:
        return False, f"fuera de España («{loc}»)"
    mode = job.remote_type.value
    if job.remote_type is not RemoteType.UNKNOWN and mode not in search.work_modes_ok:
        return False, f"modalidad {mode} no está en work_modes_ok"
    cities = [_fold(c) for c in search.locations.onsite_cities]
    if not cities:
        return True, "España"
    floc = _fold(loc)
    for c in cities:
        if _contains_word(floc, c):
            return True, f"en {c.title()}"
    without_country = re.sub(r"(?i)spain|españa|espana", "", loc)
    if is_spain(loc) and not any(ch.isalpha() for ch in without_country):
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
