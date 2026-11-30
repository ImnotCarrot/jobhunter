"""Caché de respuestas del LLM en la tabla `llm_cache`.

Clave = sha256 del JSON canónico de todo lo que determina la respuesta: tipo de llamada,
modelo, mensajes (el prompt renderizado ya incluye la versión de la plantilla), esquema,
opciones (num_ctx, temperature…) y thinking. Solo se guardan respuestas ya validadas.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from jobhunter.db.models import LLMCache as LLMCacheRow
from jobhunter.db.session import session_scope


def cache_key(**parts: Any) -> str:
    canonical = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class LLMCache:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def get(self, key: str) -> str | None:
        with session_scope(self._sf) as s:
            row = s.get(LLMCacheRow, key)
            return row.response if row else None

    def put(self, key: str, response: str) -> None:
        with session_scope(self._sf) as s:
            row = s.get(LLMCacheRow, key)
            if row is None:
                s.add(LLMCacheRow(key=key, response=response))
            else:
                row.response = response
