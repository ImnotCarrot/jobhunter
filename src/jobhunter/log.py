"""Logging estructurado (structlog) sin datos personales.

- Consola: formato legible (stderr). Fichero: JSON por línea en data/logs/jobhunter.log.
- `redact_pii` elimina claves sensibles y enmascara emails/teléfonos en cualquier texto.
  Aun así, la norma es no pasar nunca datos del CV o del perfil al logger.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import structlog

REDACTED = "[REDACTED]"

SENSITIVE_KEYS = frozenset(
    {
        "email", "phone", "full_name", "candidate", "profile", "address",
        "cv", "master_cv", "resume", "letter", "cover_letter", "voice",
        "linkedin", "github", "portfolio",
        "prompt", "messages", "response", "content", "system", "user_prompt",
        "password", "token", "api_key", "app_key", "secret", "authorization",
    }
)  # fmt: skip

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Secuencias tipo teléfono; se exige >= 9 dígitos para no tocar fechas ni ids cortos.
_PHONE_RE = re.compile(r"(?<![\w-])\+?\d[\d .()-]{7,}\d(?![\w-])")


def _mask_phone(match: re.Match[str]) -> str:
    digits = sum(ch.isdigit() for ch in match.group(0))
    return "[PHONE]" if digits >= 9 else match.group(0)


def scrub_text(text: str) -> str:
    text = _EMAIL_RE.sub("[EMAIL]", text)
    return _PHONE_RE.sub(_mask_phone, text)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, Mapping):
        return {
            k: REDACTED if str(k).lower() in SENSITIVE_KEYS else _scrub(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set):
        return type(value)(_scrub(v) for v in value)
    return value


def redact_pii(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Procesador structlog: redacta claves sensibles y enmascara PII en textos."""
    return _scrub(event_dict)


def configure_logging(
    level: str = "INFO", log_dir: Path | None = None, console_level: str | None = None
) -> None:
    """Configura structlog + logging estándar. Idempotente.

    `level` aplica al fichero; `console_level` (por defecto = `level`) a la consola.
    """
    console_level = console_level or level
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_pii,
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_jobhunter", False):
            root.removeHandler(h)
            h.close()

    console = logging.StreamHandler()
    console.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.dev.ConsoleRenderer(colors=False),
            foreign_pre_chain=shared,
        )
    )
    console.setLevel(console_level)
    console._jobhunter = True  # type: ignore[attr-defined]
    root.addHandler(console)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            log_dir / "jobhunter.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        fh.setFormatter(
            structlog.stdlib.ProcessorFormatter(
                processor=structlog.processors.JSONRenderer(ensure_ascii=False),
                foreign_pre_chain=shared,
            )
        )
        fh.setLevel(level)
        fh._jobhunter = True  # type: ignore[attr-defined]
        root.addHandler(fh)

    root.setLevel("DEBUG")  # cada handler filtra con su propio nivel
    # Librerías ruidosas: solo avisos.
    for noisy in ("httpx", "httpcore", "alembic", "sqlalchemy"):
        logging.getLogger(noisy).setLevel("WARNING")


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
