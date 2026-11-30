"""Contrato común de los clientes LLM (real y fake) y métricas por llamada."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

CallKind = Literal["structured", "text", "embed"]


@dataclass
class CallMetrics:
    """Métricas de una llamada. Sin contenido: seguro para logs."""

    model: str
    task: str
    kind: CallKind
    attempts: int = 1
    cached: bool = False
    valid_first_try: bool = True
    ok: bool = True
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0  # reloj de pared, todos los intentos
    load_s: float = 0.0  # carga del modelo en memoria (Ollama)
    eval_s: float = 0.0  # tiempo de generación (Ollama)
    think: bool = False

    @property
    def tokens_per_s(self) -> float:
        return self.completion_tokens / self.eval_s if self.eval_s > 0 else 0.0

    def as_log(self) -> dict[str, object]:
        d = asdict(self)
        d["tokens_per_s"] = round(self.tokens_per_s, 1)
        for k in ("latency_s", "load_s", "eval_s"):
            d[k] = round(d[k], 3)
        return d


MetricsCallback = Callable[[CallMetrics], None]


@runtime_checkable
class LLMClient(Protocol):
    """Interfaz que usa el resto de la app. Implementaciones: OllamaLLMClient, FakeLLMClient."""

    last_metrics: CallMetrics | None

    def generate_structured(
        self,
        schema: type[T],
        system: str,
        user: str,
        *,
        task: str,
        temperature: float | None = None,
        use_cache: bool = True,
    ) -> T: ...

    def generate_text(
        self,
        system: str,
        user: str,
        *,
        task: str,
        temperature: float | None = None,
        use_cache: bool = True,
        think: bool | None = None,
    ) -> str: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...
