"""Ajustes editables desde la interfaz: modelo activo (config/app.yaml) y perfil (profile.yaml).

Se escribe en round-trip con ruamel (conserva comentarios y orden), se valida con el mismo
esquema Pydantic que usa la app ANTES de escribir y se deja una copia `.bak`. Los errores del
perfil no muestran valores (datos personales), igual que `load_profile`.
"""

from __future__ import annotations

import io
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from jobhunter.config import (
    AppConfig,
    ConfigError,
    ProfileConfig,
    _format_validation_error,
    get_paths,
)
from jobhunter.cv.yamlio import load_rt, make_yaml, to_commented, write_atomic
from jobhunter.log import get_logger

log = get_logger("settings")


# --------------------------------------------------------------------------- modelos LLM


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_gb: float
    capabilities: list[str]

    @property
    def generates(self) -> bool:
        return "completion" in self.capabilities or not self.capabilities

    @property
    def embeds(self) -> bool:
        return "embedding" in self.capabilities


def list_models(app_cfg: AppConfig) -> list[ModelInfo]:
    """Modelos instalados en Ollama con sus capacidades (lanza LLMError si no responde)."""
    from jobhunter.llm.client import OllamaLLMClient

    client = OllamaLLMClient(app_cfg.llm)
    return [
        ModelInfo(m.model, (m.size or 0) / 1024**3, list(client.capabilities(m.model)))
        for m in client.installed_models()
    ]


def _backup(path: Path) -> None:
    if path.is_file():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))


def _dump(data: Any) -> str:
    buf = io.StringIO()
    make_yaml().dump(data, buf)
    return buf.getvalue()


def set_generation_model(name: str, *, path: Path | None = None) -> AppConfig:
    """Cambia `llm.generation_model` en config/app.yaml conservando el resto del fichero."""
    name = name.strip()
    if not name:
        raise ConfigError("Elige un modelo.")
    path = path or get_paths().app_yaml
    data = load_rt(path)
    if data.get("llm") is None:
        data["llm"] = to_commented({})
    data["llm"]["generation_model"] = name
    text = _dump(data)
    try:
        cfg = AppConfig.model_validate(yaml.safe_load(text))
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(path.name, exc, show_values=True)) from None
    _backup(path)
    write_atomic(path, text)
    log.info("generation model changed", model=name)
    return cfg


# --------------------------------------------------------------------------- perfil


def _validate_profile(text: str, filename: str = "profile.yaml") -> ProfileConfig:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (línea {mark.line + 1}, columna {mark.column + 1})" if mark else ""
        raise ConfigError(f"{filename}: YAML inválido{where}.") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{filename}: el nivel superior debe ser un mapa clave: valor.")
    try:
        return ProfileConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(filename, exc, show_values=False)) from None


def read_profile_text(path: Path | None = None) -> str:
    path = path or get_paths().profile_yaml
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def check_profile_text(text: str) -> ProfileConfig:
    """Valida el YAML del perfil sin escribirlo (para el editor en vivo)."""
    return _validate_profile(text)


def save_profile_text(text: str, *, path: Path | None = None) -> ProfileConfig:
    path = path or get_paths().profile_yaml
    profile = _validate_profile(text, path.name)
    _backup(path)
    write_atomic(path, text if text.endswith("\n") else text + "\n")
    log.info("profile saved", mode="yaml")
    return profile


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == [] or v == {}


def _merge(target: Any, new: dict[str, Any]) -> None:
    """Copia `new` sobre el mapa round-trip sin tocar lo que no cambia (conserva comentarios)."""
    for key, value in new.items():
        if isinstance(value, dict):
            if key not in target or not isinstance(target[key], dict):
                if all(_empty(v) for v in value.values()):
                    continue
                target[key] = to_commented({})
            _merge(target[key], value)
        elif key in target:
            if target[key] != value:
                target[key] = to_commented(value)
        elif not _empty(value):
            target[key] = to_commented(value)


def save_profile_data(data: dict[str, Any], *, path: Path | None = None) -> ProfileConfig:
    """Guarda el perfil desde el formulario: valida, fusiona en el YAML existente y escribe."""
    path = path or get_paths().profile_yaml
    try:
        ProfileConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(path.name, exc, show_values=False)) from None
    target = load_rt(path) if path.is_file() else None
    if target is None:
        target = to_commented({})
    _merge(target, data)
    return save_profile_text(_dump(target), path=path)
