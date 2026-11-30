"""FakeLLMClient: implementación del Protocol LLMClient para tests (sin Ollama)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel

from jobhunter.llm.base import CallMetrics
from jobhunter.llm.errors import StructuredOutputError

T = TypeVar("T", bound=BaseModel)

# Respuesta por tarea: dict/str JSON (structured), BaseModel, str (texto) o callable(system, user).
Response = Any


@dataclass
class FakeCall:
    kind: str
    task: str
    system: str
    user: str
    schema: str | None = None
    temperature: float | None = None


@dataclass
class FakeLLMClient:
    responses: dict[str, Response] = field(default_factory=dict)
    model: str = "fake-model"
    embedding_dim: int = 8
    calls: list[FakeCall] = field(default_factory=list)
    last_metrics: CallMetrics | None = None

    def _resolve(self, task: str, system: str, user: str) -> Any:
        if task not in self.responses:
            raise KeyError(f"FakeLLMClient: sin respuesta configurada para la tarea '{task}'")
        resp = self.responses[task]
        if callable(resp) and not isinstance(resp, type):
            resp = resp(system, user)
        return resp

    def generate_structured(
        self,
        schema: type[T],
        system: str,
        user: str,
        *,
        task: str,
        temperature: float | None = None,
        use_cache: bool = True,
    ) -> T:
        self.calls.append(FakeCall("structured", task, system, user, schema.__name__, temperature))
        resp = self._resolve(task, system, user)
        try:
            if isinstance(resp, schema):
                result = resp
            elif isinstance(resp, BaseModel):
                result = schema.model_validate(resp.model_dump())
            elif isinstance(resp, str):
                result = schema.model_validate_json(resp)
            else:
                result = schema.model_validate(resp)
        except ValueError as exc:
            raise StructuredOutputError(schema.__name__, 1, [str(exc)[:200]]) from None
        self.last_metrics = CallMetrics(model=self.model, task=task, kind="structured")
        return result

    def generate_text(
        self,
        system: str,
        user: str,
        *,
        task: str,
        temperature: float | None = None,
        use_cache: bool = True,
        think: bool | None = None,
    ) -> str:
        self.calls.append(FakeCall("text", task, system, user, None, temperature))
        resp = self._resolve(task, system, user)
        self.last_metrics = CallMetrics(model=self.model, task=task, kind="text")
        return resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False)

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Vector determinista derivado del hash del texto (mismo texto → mismo vector)."""
        out = []
        for t in texts:
            digest = hashlib.sha256(t.encode("utf-8")).digest()
            out.append([b / 255 for b in digest[: self.embedding_dim]])
        self.calls.append(FakeCall("embed", "embed", "", f"{len(texts)} textos"))
        self.last_metrics = CallMetrics(model="fake-embed", task="embed", kind="embed")
        return out
