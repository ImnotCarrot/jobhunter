"""Diccionario de alias de tecnologías (JS = JavaScript, Postgres = PostgreSQL, K8s = Kubernetes…).

Base en `cv/tech_aliases.yaml` (con el paquete) + `config/tech_aliases.yaml` opcional del
usuario, que se fusiona. La comparación ignora mayúsculas, espacios y . - _ (pero no + ni #,
para distinguir C, C++ y C#).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

BASE_FILE = Path(__file__).with_name("tech_aliases.yaml")

_STRIP_RE = re.compile(r"[\s.\-_/]+")


def norm_key(name: str) -> str:
    """Clave de comparación: minúsculas, sin espacios ni . - _ /"""
    key = _STRIP_RE.sub("", name.strip().lower())
    return key or name.strip().lower()


def _read(path: Path) -> dict[str, list[str]]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: debe ser un mapa 'Canónico: [alias, …]'")
    out: dict[str, list[str]] = {}
    for canonical, aliases in data.items():
        if aliases is None:
            aliases = []
        if not isinstance(aliases, list):
            raise ValueError(f"{path.name}: los alias de '{canonical}' deben ser una lista")
        out[str(canonical)] = [str(a) for a in aliases]
    return out


@dataclass
class TechAliases:
    canonical: dict[str, list[str]] = field(default_factory=dict)  # canónico -> alias
    _index: dict[str, str] = field(default_factory=dict, repr=False)  # clave -> canónico

    @classmethod
    def load(cls, user_file: Path | None = None) -> TechAliases:
        merged = _read(BASE_FILE)
        if user_file is not None and user_file.is_file():
            for canonical, aliases in _read(user_file).items():
                # si el usuario usa como canónico un alias existente, se respeta su canónico
                existing = next(
                    (c for c in merged if norm_key(c) == norm_key(canonical)), None
                )
                key = existing or canonical
                merged[key] = sorted({*merged.get(key, []), *aliases}, key=str.lower)
        inst = cls(canonical=merged)
        inst._build()
        return inst

    def _build(self) -> None:
        self._index = {}
        for canonical in self.canonical:
            self._index[norm_key(canonical)] = canonical
        for canonical, aliases in self.canonical.items():
            for a in aliases:
                # un alias nunca pisa a otro canónico (p. ej. "Next" vs "Next.js")
                self._index.setdefault(norm_key(a), canonical)

    def normalize(self, name: str) -> str:
        """Nombre canónico si se conoce; si no, el nombre original sin espacios sobrantes."""
        cleaned = " ".join(name.split())
        return self._index.get(norm_key(cleaned), cleaned)

    def is_known(self, name: str) -> bool:
        return norm_key(name) in self._index

    def aliases_for(self, canonical: str) -> list[str]:
        return list(self.canonical.get(self.normalize(canonical), []))


@lru_cache(maxsize=4)
def _cached(user_file: str | None) -> TechAliases:
    return TechAliases.load(Path(user_file) if user_file else None)


def get_aliases(user_file: Path | None = None) -> TechAliases:
    """Alias base + config/tech_aliases.yaml (si existe)."""
    if user_file is None:
        from jobhunter.config import get_paths

        user_file = get_paths().config_dir / "tech_aliases.yaml"
    return _cached(str(user_file))


def normalize_tech(name: str) -> str:
    return get_aliases().normalize(name)
