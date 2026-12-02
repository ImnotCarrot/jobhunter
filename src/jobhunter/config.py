"""Carga y validación de la configuración (config/app.yaml, config/profile.yaml, .env).

Los mensajes de error están pensados para el usuario final: dicen qué fichero, qué campo
y cómo arreglarlo. Nunca incluyen valores de profile.yaml (datos personales).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

# --------------------------------------------------------------------------- rutas


def _detect_root() -> Path:
    """Raíz del proyecto: JOBHUNTER_HOME, o la carpeta que contiene pyproject.toml."""
    env_home = os.environ.get("JOBHUNTER_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    # Instalación editable: src/jobhunter/config.py -> raíz = parents[2]
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "pyproject.toml").is_file():
        return candidate
    for parent in [Path.cwd(), *Path.cwd().parents]:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd()


class EnvSettings(BaseSettings):
    """Variables de entorno / .env (prefijo JOBHUNTER_)."""

    model_config = SettingsConfigDict(
        env_prefix="JOBHUNTER_", env_file_encoding="utf-8", extra="ignore"
    )

    home: Path | None = None
    db_url: str | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Alertas por email (IMAP, solo lectura). Contraseña de aplicación, nunca la principal.
    imap_user: str | None = None
    imap_password: SecretStr | None = None


@dataclass(frozen=True)
class Paths:
    root: Path
    config_dir: Path
    data_dir: Path
    log_dir: Path
    db_url: str

    @property
    def app_yaml(self) -> Path:
        return self.config_dir / "app.yaml"

    @property
    def profile_yaml(self) -> Path:
        return self.config_dir / "profile.yaml"


def load_env(root: Path | None = None) -> EnvSettings:
    root = root or _detect_root()
    return EnvSettings(_env_file=root / ".env")  # type: ignore[call-arg]


def get_paths(root: Path | None = None) -> Paths:
    root = root or _detect_root()
    env = load_env(root)
    if env.home:
        root = env.home.resolve()
    data_dir = root / "data"
    db_url = env.db_url or f"sqlite:///{(data_dir / 'jobhunter.db').as_posix()}"
    return Paths(
        root=root,
        config_dir=root / "config",
        data_dir=data_dir,
        log_dir=data_dir / "logs",
        db_url=db_url,
    )


# --------------------------------------------------------------------------- app.yaml


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LLMConfig(_Strict):
    host: str = "http://localhost:11434"
    generation_model: str = ""
    embedding_model: str = "bge-m3"
    num_ctx: int = Field(8192, ge=512, le=262144)
    temperature_extract: float = Field(0.2, ge=0, le=2)
    temperature_write: float = Field(0.6, ge=0, le=2)
    keep_alive: str = "10m"
    timeout_s: float = Field(300, gt=0)
    connect_timeout_s: float = Field(5, gt=0)
    max_retries: int = Field(2, ge=0, le=5)
    embed_batch_size: int = Field(32, ge=1, le=1024)
    # Modo "thinking" por tarea (p. ej. extract_requirements: false). Ausente = desactivado.
    think: dict[str, bool] = Field(default_factory=dict)

    @field_validator("host")
    @classmethod
    def _host_is_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("debe empezar por http:// o https://")
        return v.rstrip("/")


DEFAULT_USER_AGENT = "JobHunter/0.1 (personal job search assistant; local, low-volume)"


class CollectionConfig(_Strict):
    enabled_sources: list[str] = Field(default_factory=lambda: ["manual"])
    # Cada cuántas horas ejecuta `jobs fetch` la tarea programada (scripts/schedule.ps1).
    schedule_hours: int = Field(6, ge=1, le=24)
    # Al abrir la app de escritorio se lanza «Buscar ahora» (recolectar → analizar → puntuar).
    search_on_start: bool = True
    # La búsqueda automática de arranque se salta las fuentes recolectadas hace menos de N
    # minutos (abrir la app varias veces seguidas no repite 2 min de descargas). El botón
    # «Buscar nuevas ofertas» y `jobs fetch` siempre recolectan. 0 = no saltar nada.
    startup_min_interval_minutes: int = Field(60, ge=0)
    deactivate_after_missing_runs: int = Field(3, ge=1)
    # Fuentes paginadas/parciales: inactivar si no se ven en N días.
    stale_after_days: int = Field(30, ge=1)
    user_agent: str = DEFAULT_USER_AGENT
    # Intervalo mínimo entre ejecuciones por fuente (p. ej. Remotive pide máx. 4/día).
    min_interval_minutes: dict[str, int] = Field(default_factory=lambda: {"remotive": 360})
    # Páginas máximas por fuente paginada.
    max_pages: dict[str, int] = Field(default_factory=lambda: {"arbeitnow": 2, "adzuna": 2})
    # Segundos mínimos entre peticiones al mismo dominio.
    domain_delay_s: float = Field(1.0, ge=0)
    http_timeout_s: float = Field(30, gt=0)
    http_max_retries: int = Field(3, ge=0, le=6)

    @field_validator("user_agent")
    @classmethod
    def _ua_identifiable(cls, v: str) -> str:
        if "jobhunter" not in v.lower():
            raise ValueError("el User-Agent debe identificar la app (contener 'JobHunter')")
        return v


class MatchingWeights(_Strict):
    skills: float = Field(0.37, ge=0)
    embedding: float = Field(0.21, ge=0)
    seniority: float = Field(0.26, ge=0)
    location: float = Field(0.11, ge=0)
    language: float = Field(0.05, ge=0)

    @model_validator(mode="after")
    def _sum_to_one(self) -> MatchingWeights:
        total = sum(self.model_dump().values())
        if not math.isclose(total, 1.0, abs_tol=1e-6):
            raise ValueError(f"los pesos deben sumar 1.0 (suman {total:.3f})")
        return self


class MatchingConfig(_Strict):
    top_n_for_llm_analysis: int = Field(50, ge=1)
    # Llamadas simultáneas a Ollama al analizar ofertas. Solo acelera si Ollama tiene
    # OLLAMA_NUM_PARALLEL>1 (medido: 3 en paralelo ≈ 1,4× más rápido que en serie).
    analysis_workers: int = Field(1, ge=1, le=8)
    weights: MatchingWeights = Field(default_factory=MatchingWeights)
    # Si existe data/learned_weights.json (ver `jobs weights train`), sustituye a `weights`.
    use_learned_weights: bool = True
    # Filtro duro: seniority (efectiva: reglas, o LLM si las reglas dicen unknown) excluida.
    hard_exclude_seniority: list[Literal["junior", "mid", "senior", "unknown"]] = Field(
        default_factory=lambda: ["senior"]
    )
    # Skills: peso de los must-have frente a los nice-to-have dentro del componente.
    must_have_share: float = Field(0.75, ge=0, le=1)
    # Crédito de una skill que solo tengo de formación (level: formación) o parecida
    # (p. ej. me piden PostgreSQL y tengo MySQL).
    training_credit: float = Field(0.5, ge=0, le=1)
    related_credit: float = Field(0.5, ge=0, le=1)
    # Similitud coseno (bge-m3) → 0..1: por debajo de floor = 0, por encima de ceil = 1.
    embedding_floor: float = Field(0.40, ge=-1, le=1)
    embedding_ceil: float = Field(0.60, ge=-1, le=1)
    # Multiplicadores sobre la puntuación final.
    noise_generic_factor: float = Field(0.85, ge=0, le=1)
    noise_spam_factor: float = Field(0.5, ge=0, le=1)
    stack_avoid_factor: float = Field(0.6, ge=0, le=1)
    # Caracteres máximos de la descripción que se envían al LLM / al modelo de embeddings.
    analysis_max_chars: int = Field(12000, ge=1000)
    embedding_max_chars: int = Field(6000, ge=500)

    @model_validator(mode="after")
    def _floor_below_ceil(self) -> MatchingConfig:
        if self.embedding_floor >= self.embedding_ceil:
            raise ValueError("embedding_floor debe ser menor que embedding_ceil")
        return self


class OutputConfig(_Strict):
    cv_mode_default: Literal["light", "full"] = "light"
    cv_max_pages: int = Field(1, ge=1, le=2)
    # Si no cabe: se compacta la letra hasta este mínimo legible y después se recorta contenido.
    cv_min_font_pt: float = Field(9.5, ge=8.5, le=10.3)
    # Límites del validador: longitud máxima de un bullet y del resumen (caracteres).
    cv_bullet_max_chars: int = Field(220, ge=80, le=600)
    cv_summary_max_chars: int = Field(450, ge=150, le=1200)
    # Temperatura para reformular/traducir el resumen y los bullets.
    cv_rewrite_temperature: float = Field(0.3, ge=0, le=1.5)


DEFAULT_BANNED_PHRASES = [
    # español (el validador pliega acentos y acepta -o/-a)
    "apasionado", "apasionada", "dinámico", "dinámica", "proactivo", "proactiva",
    "persona idónea", "candidato ideal", "candidata ideal", "equipo joven y dinámico",
    "empresa líder en el sector", "líder del sector", "líder en su sector",
    "orientado a resultados", "orientada a resultados", "fuera de la caja", "sinergias",
    "siguiente nivel", "por la presente", "estimados señores", "quedo a su entera disposición",
    "me pongo en contacto con vosotros porque he visto", "cultura innovadora",
    # inglés
    "passionate", "dynamic", "proactive", "self-starter", "go-getter", "team player",
    "perfect fit", "ideal candidate", "think outside the box", "synergy", "next level",
    "results-driven", "to whom it may concern", "dear sir or madam", "industry leader",
    "innovative culture",
]


class LetterConfig(_Strict):
    # Longitud del cuerpo de la carta (palabras, sin saludo ni despedida).
    min_words: int = Field(200, ge=50, le=600)
    max_words: int = Field(300, ge=80, le=800)
    # Fuera del rango pero dentro de ±tolerancia (0.1 = 10 %): aviso en vez de error.
    length_tolerance: float = Field(0.1, ge=0, le=0.5)
    temperature_draft: float = Field(0.6, ge=0, le=1.5)
    temperature_critique: float = Field(0.2, ge=0, le=1.5)
    temperature_revise: float = Field(0.5, ge=0, le=1.5)
    # Clichés prohibidos; se suman las frases entre comillas de «Cosas que nunca diría»
    # de config/voice.md.
    banned_phrases: list[str] = Field(default_factory=lambda: list(DEFAULT_BANNED_PHRASES))
    # Frase que habla de la empresa con más de N palabras de contenido sin respaldo en la
    # oferta, la nota o el CV = afirmación inventada sobre la empresa.
    company_claim_max_novel: int = Field(2, ge=0, le=10)
    default_tone: str = ""  # vacío = el de config/voice.md

    @model_validator(mode="after")
    def _min_below_max(self) -> LetterConfig:
        if self.min_words >= self.max_words:
            raise ValueError("letter.min_words debe ser menor que letter.max_words")
        return self


class TrackingConfig(_Strict):
    # Candidatura `applied` sin cambios durante N días → aviso en la interfaz.
    stale_applied_days: int = Field(10, ge=1, le=120)


class NotificationsConfig(_Strict):
    """Resumen diario con una notificación de escritorio (bandeja del sistema de Windows)."""

    daily_digest: bool = False
    time: str = "09:00"  # HH:MM local

    @field_validator("time")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        try:
            h, m = v.split(":")
            if not (0 <= int(h) <= 23 and 0 <= int(m) <= 59 and len(m) == 2):
                raise ValueError
        except ValueError:
            raise ValueError("time debe tener el formato HH:MM (p. ej. 09:00)") from None
        return f"{int(h):02d}:{m}"


class MailAlertsConfig(_Strict):
    """Lectura (solo lectura) de mis propias alertas de empleo por IMAP."""

    enabled: bool = False
    host: str = "imap.gmail.com"
    port: int = Field(993, ge=1, le=65535)
    folder: str = "JobAlerts"          # carpeta o etiqueta (Gmail: la etiqueta es una carpeta)
    # Solo se leen mensajes cuyo remitente contenga alguno de estos textos (vacío = todos).
    senders: list[str] = Field(default_factory=lambda: ["linkedin.com", "infojobs.net"])
    lookback_days: int = Field(14, ge=1, le=90)
    max_messages: int = Field(100, ge=1, le=500)
    # Regex adicionales (sobre la URL) para reconocer enlaces de oferta de otras webs.
    extra_link_patterns: list[str] = Field(default_factory=list)


class AppConfig(_Strict):
    allow_cloud_llm: bool = False
    llm: LLMConfig = Field(default_factory=LLMConfig)
    collection: CollectionConfig = Field(default_factory=CollectionConfig)
    matching: MatchingConfig = Field(default_factory=MatchingConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    letter: LetterConfig = Field(default_factory=LetterConfig)
    tracking: TrackingConfig = Field(default_factory=TrackingConfig)
    mail_alerts: MailAlertsConfig = Field(default_factory=MailAlertsConfig)
    notifications: NotificationsConfig = Field(default_factory=NotificationsConfig)

    @model_validator(mode="after")
    def _local_llm_only(self) -> AppConfig:
        if not self.allow_cloud_llm and not is_local_host(self.llm.host):
            raise ValueError(
                f"llm.host ({self.llm.host}) no es local y allow_cloud_llm es false; "
                "usa http://localhost:11434 o activa allow_cloud_llm conscientemente"
            )
        return self


LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


def is_local_host(url: str) -> bool:
    from urllib.parse import urlsplit

    return (urlsplit(url).hostname or "").lower() in LOCAL_HOSTNAMES


# --------------------------------------------------------------------------- profile.yaml


class Links(_Strict):
    github: str = ""
    linkedin: str = ""
    portfolio: str = ""


class LanguageLevel(_Strict):
    lang: str
    level: str


class Candidate(_Strict):
    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    links: Links = Field(default_factory=Links)
    languages: list[LanguageLevel] = Field(default_factory=list)
    # Disponibilidad que puede citar la carta (p. ej. "inmediata, jornada completa").
    availability: str = ""


class Locations(_Strict):
    remote_countries: list[str] = Field(default_factory=list)
    onsite_cities: list[str] = Field(default_factory=list)
    # Límite geográfico: descarta ofertas que exigen estar/residir fuera de Europa, aunque la
    # API no traiga ubicación (se mira también la descripción).
    europe_only: bool = True


class Search(_Strict):
    roles_include: list[str] = Field(default_factory=list)
    roles_exclude_title: list[str] = Field(default_factory=list)
    seniority_target: list[str] = Field(default_factory=lambda: ["junior"])
    max_years_required: int = Field(1, ge=0)
    work_modes_ok: list[Literal["remote", "hybrid", "onsite"]] = Field(
        default_factory=lambda: ["remote", "hybrid", "onsite"]
    )
    locations: Locations = Field(default_factory=Locations)
    languages_ok: list[str] = Field(default_factory=lambda: ["es"])
    stack_preferred: list[str] = Field(default_factory=list)
    stack_avoid: list[str] = Field(default_factory=list)


class ProfileConfig(_Strict):
    candidate: Candidate = Field(default_factory=Candidate)
    search: Search = Field(default_factory=Search)


# --------------------------------------------------------------------------- carga


class ConfigError(Exception):
    """Error de configuración con mensaje legible y acción para arreglarlo."""


def _read_yaml(path: Path) -> dict[str, Any]:
    example = path.with_name(path.stem + ".example" + path.suffix)
    if not path.is_file():
        hint = (
            f"copia {example.name} a {path.name} y rellénalo"
            if example.is_file()
            else "crea el fichero"
        )
        raise ConfigError(f"No existe {path}. Acción: {hint}.")
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        where = ""
        mark = getattr(exc, "problem_mark", None)
        if mark is not None:
            where = f" (línea {mark.line + 1}, columna {mark.column + 1})"
        problem = getattr(exc, "problem", None) or "sintaxis inválida"
        raise ConfigError(f"{path.name}: YAML inválido{where}: {problem}.") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{path.name}: no está en UTF-8. Guárdalo como UTF-8.") from None
    if data is None:
        raise ConfigError(f"{path.name} está vacío. Acción: copia {example.name} y rellénalo.")
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: el nivel superior debe ser un mapa clave: valor.")
    return data


_MSG_ES = {
    "extra_forbidden": "campo desconocido (¿errata?)",
    "missing": "campo obligatorio ausente",
}


def _format_validation_error(
    filename: str, exc: ValidationError, *, show_values: bool
) -> str:
    lines = [f"{filename} no es válido:"]
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "(raíz)"
        msg = _MSG_ES.get(err["type"], err["msg"].removeprefix("Value error, "))
        if show_values and err["type"] not in ("missing", "extra_forbidden"):
            msg += f" (valor: {err.get('input')!r})"
        lines.append(f"  - {loc}: {msg}")
    example = filename.replace(".", ".example.", 1)
    lines.append(f"Acción: corrige esos campos (compara con {example}).")
    return "\n".join(lines)


def load_app_config(path: Path | None = None) -> AppConfig:
    path = path or get_paths().app_yaml
    data = _read_yaml(path)
    try:
        return AppConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(path.name, exc, show_values=True)) from None


def load_profile(path: Path | None = None) -> ProfileConfig:
    path = path or get_paths().profile_yaml
    data = _read_yaml(path)
    try:
        return ProfileConfig.model_validate(data)
    except ValidationError as exc:
        # Sin valores: el perfil contiene datos personales.
        raise ConfigError(_format_validation_error(path.name, exc, show_values=False)) from None


@lru_cache(maxsize=1)
def get_app_config() -> AppConfig:
    return load_app_config()
