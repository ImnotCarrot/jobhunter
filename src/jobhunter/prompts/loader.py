"""Cargador de plantillas de prompt versionadas (`src/jobhunter/prompts/*.md.j2`).

Cada plantilla empieza con una cabecera:

    ---
    version: 3
    ---

La versión se guarda con cada documento generado (trazabilidad) y, al formar parte del texto
renderizado, cambia la clave de la caché del LLM cuando se edita un prompt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import jinja2

PROMPTS_DIR = Path(__file__).resolve().parent
SUFFIX = ".md.j2"

_HEADER_RE = re.compile(r"\A---\s*\n(?P<head>.*?)\n---\s*\n", re.DOTALL)
_VERSION_RE = re.compile(r"^version:\s*(?P<v>[\w.\-]+)\s*$", re.MULTILINE)


class PromptError(Exception):
    pass


@dataclass(frozen=True)
class RenderedPrompt:
    name: str
    version: str
    text: str

    @property
    def ref(self) -> str:
        """Identificador para trazabilidad: nombre@versión."""
        return f"{self.name}@{self.version}"


def _path(name: str, prompts_dir: Path) -> Path:
    path = prompts_dir / f"{name}{SUFFIX}"
    if not path.is_file():
        raise PromptError(f"No existe la plantilla de prompt '{name}' ({path}).")
    return path


def parse_template(raw: str, name: str = "?") -> tuple[str, str]:
    """Separa cabecera y cuerpo. Devuelve (cuerpo, versión)."""
    raw = raw.replace("\r\n", "\n")
    m = _HEADER_RE.match(raw)
    if not m:
        raise PromptError(f"La plantilla '{name}' no empieza con la cabecera '---/version:/---'.")
    v = _VERSION_RE.search(m.group("head"))
    if not v:
        raise PromptError(f"La plantilla '{name}' no declara 'version:' en su cabecera.")
    return raw[m.end() :], v.group("v")


def load_prompt(name: str, prompts_dir: Path = PROMPTS_DIR) -> tuple[str, str]:
    """Devuelve (texto de la plantilla sin cabecera, versión)."""
    raw = _path(name, prompts_dir).read_text(encoding="utf-8")
    return parse_template(raw, name)


@lru_cache(maxsize=4)
def _env(prompts_dir: Path) -> jinja2.Environment:
    return jinja2.Environment(
        undefined=jinja2.StrictUndefined,
        autoescape=False,
        keep_trailing_newline=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render_prompt(name: str, prompts_dir: Path = PROMPTS_DIR, **context: Any) -> RenderedPrompt:
    body, version = load_prompt(name, prompts_dir)
    try:
        text = _env(prompts_dir).from_string(body).render(**context)
    except jinja2.UndefinedError as exc:
        raise PromptError(f"Plantilla '{name}': falta una variable ({exc.message}).") from None
    return RenderedPrompt(name=name, version=version, text=text.strip() + "\n")


def available_prompts(prompts_dir: Path = PROMPTS_DIR) -> list[str]:
    return sorted(p.name.removesuffix(SUFFIX) for p in prompts_dir.glob(f"*{SUFFIX}"))
