"""Cliente LLM sobre la API local de Ollama.

- Salida estructurada: parámetro `format` con el JSON Schema del modelo Pydantic, validación
  y hasta `max_retries` reintentos pasando el error de validación al modelo como feedback.
- Texto libre y embeddings por lotes.
- num_ctx, temperature, keep_alive, timeouts y thinking por tarea salen de `LLMConfig`.
- Métricas por llamada al log (`llm_call`), nunca prompts ni respuestas.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar

import httpx
import ollama
from pydantic import BaseModel, ValidationError

from jobhunter.config import LLMConfig
from jobhunter.llm.base import CallKind, CallMetrics, MetricsCallback
from jobhunter.llm.cache import LLMCache, cache_key
from jobhunter.llm.errors import (
    LLMError,
    LLMNotConfiguredError,
    LLMTimeoutError,
    ModelNotFoundError,
    OllamaUnavailableError,
    StructuredOutputError,
)
from jobhunter.log import get_logger

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")

log = get_logger("llm")

NS = 1e9


def output_json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema para `format`, con TODAS las propiedades obligatorias.

    Pydantic no marca como `required` los campos con valor por defecto, y los modelos tienden
    a omitirlos (p. ej. listas de skills). Exigirlas obliga a rellenarlas (o poner null/[]).
    """
    js = copy.deepcopy(schema.model_json_schema())

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and isinstance(node.get("properties"), dict):
                node["required"] = list(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(js)
    return js


def format_validation_errors(exc: ValidationError, limit: int = 8) -> list[str]:
    """Errores de Pydantic como 'ruta: mensaje' (sin los valores de entrada)."""
    out = []
    for err in exc.errors()[:limit]:
        loc = ".".join(str(p) for p in err["loc"]) or "(raíz)"
        out.append(f"{loc}: {err['msg']}")
    return out


def retry_feedback(errors: list[str]) -> str:
    bullet = "\n".join(f"- {e}" for e in errors)
    return (
        "Tu respuesta anterior no es válida para el esquema JSON pedido. Errores:\n"
        f"{bullet}\n"
        "Devuelve de nuevo la respuesta completa corregida: solo el objeto JSON, "
        "sin texto adicional ni bloques de código. No inventes datos para rellenar campos."
    )


class OllamaLLMClient:
    def __init__(
        self,
        config: LLMConfig,
        *,
        cache: LLMCache | None = None,
        ollama_client: Any | None = None,
        model: str | None = None,
    ) -> None:
        self.config = config
        self.cache = cache
        self.model = model or config.generation_model
        self._client = ollama_client or ollama.Client(
            host=config.host,
            timeout=httpx.Timeout(config.timeout_s, connect=config.connect_timeout_s),
        )
        self._local = threading.local()
        self.on_metrics: list[MetricsCallback] = []

    @property
    def last_metrics(self) -> CallMetrics | None:
        """Métricas de la última llamada **de este hilo** (el análisis llama en paralelo)."""
        return getattr(self._local, "metrics", None)

    @last_metrics.setter
    def last_metrics(self, value: CallMetrics | None) -> None:
        self._local.metrics = value

    # ------------------------------------------------------------------ helpers

    def _require_model(self) -> str:
        if not self.model:
            raise LLMNotConfiguredError()
        return self.model

    def _options(self, temperature: float) -> dict[str, Any]:
        return {"num_ctx": self.config.num_ctx, "temperature": temperature}

    def think_for(self, task: str) -> bool:
        return self.config.think.get(task, False)

    def _call(self, model: str, fn: Callable[[], R]) -> R:
        """Ejecuta una llamada a Ollama traduciendo errores a LLMError legibles."""
        try:
            return fn()
        except LLMError:
            raise
        except httpx.TimeoutException:
            raise LLMTimeoutError(model, self.config.timeout_s) from None
        except (ConnectionError, httpx.ConnectError, httpx.NetworkError):
            raise OllamaUnavailableError(self.config.host) from None
        except ollama.ResponseError as exc:
            if exc.status_code == 404:
                raise ModelNotFoundError(model, self._safe_list()) from None
            raise LLMError(f"Ollama devolvió un error ({exc.status_code}): {exc.error}") from None

    def _safe_list(self) -> list[str]:
        try:
            return self.list_models()
        except Exception:  # noqa: BLE001
            return []

    def _emit(self, metrics: CallMetrics) -> None:
        self.last_metrics = metrics
        log.info("llm_call", **metrics.as_log())
        for cb in self.on_metrics:
            cb(metrics)

    @staticmethod
    def _add_usage(m: CallMetrics, resp: Any) -> None:
        m.prompt_tokens += getattr(resp, "prompt_eval_count", None) or 0
        m.completion_tokens += getattr(resp, "eval_count", None) or 0
        m.eval_s += (getattr(resp, "eval_duration", None) or 0) / NS
        m.load_s += (getattr(resp, "load_duration", None) or 0) / NS

    def _chat(
        self, model: str, messages: list[dict[str, str]], *, fmt: Any, temperature: float,
        think: bool,
    ) -> Any:  # fmt: skip
        return self._call(
            model,
            lambda: self._client.chat(
                model=model,
                messages=messages,
                format=fmt,
                options=self._options(temperature),
                keep_alive=self.config.keep_alive,
                think=think,
                stream=False,
            ),
        )

    def _cache_key(
        self, kind: CallKind, model: str, messages: list[dict[str, str]], schema: Any,
        temperature: float, think: bool,
    ) -> str:  # fmt: skip
        return cache_key(
            kind=kind, model=model, messages=messages, schema=schema,
            options=self._options(temperature), think=think,
        )  # fmt: skip

    # ------------------------------------------------------------------ API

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
        model = self._require_model()
        temp = self.config.temperature_extract if temperature is None else temperature
        think = self.think_for(task)
        json_schema = output_json_schema(schema)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        metrics = CallMetrics(model=model, task=task, kind="structured", think=think, attempts=0)
        started = time.perf_counter()

        key = None
        if use_cache and self.cache is not None:
            key = self._cache_key("structured", model, messages, json_schema, temp, think)
            hit = self.cache.get(key)
            if hit is not None:
                try:
                    result = schema.model_validate_json(hit)
                except ValidationError:
                    pass  # el esquema cambió: se recalcula y se sobrescribe
                else:
                    metrics.cached = True
                    metrics.latency_s = time.perf_counter() - started
                    self._emit(metrics)
                    return result

        errors: list[str] = []
        for attempt in range(1, self.config.max_retries + 2):
            metrics.attempts = attempt
            resp = self._chat(model, messages, fmt=json_schema, temperature=temp, think=think)
            self._add_usage(metrics, resp)
            content = (resp.message.content or "").strip()
            try:
                result = schema.model_validate_json(content)
            except ValidationError as exc:
                errors = format_validation_errors(exc)
                metrics.valid_first_try = False
                messages = [
                    *messages,
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": retry_feedback(errors)},
                ]
                continue
            metrics.latency_s = time.perf_counter() - started
            self._emit(metrics)
            if key is not None:
                self.cache.put(key, result.model_dump_json())  # type: ignore[union-attr]
            return result

        metrics.ok = False
        metrics.latency_s = time.perf_counter() - started
        self._emit(metrics)
        raise StructuredOutputError(schema.__name__, metrics.attempts, errors)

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
        model = self._require_model()
        temp = self.config.temperature_write if temperature is None else temperature
        think = self.think_for(task) if think is None else think
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        metrics = CallMetrics(model=model, task=task, kind="text", think=think)
        started = time.perf_counter()

        key = None
        if use_cache and self.cache is not None:
            key = self._cache_key("text", model, messages, None, temp, think)
            hit = self.cache.get(key)
            if hit is not None:
                metrics.cached = True
                metrics.latency_s = time.perf_counter() - started
                self._emit(metrics)
                return hit

        resp = self._chat(model, messages, fmt=None, temperature=temp, think=think)
        self._add_usage(metrics, resp)
        text = (resp.message.content or "").strip()
        metrics.latency_s = time.perf_counter() - started
        self._emit(metrics)
        if key is not None and text:
            self.cache.put(key, text)  # type: ignore[union-attr]
        return text

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self.config.embedding_model
        metrics = CallMetrics(model=model, task="embed", kind="embed", attempts=0)
        started = time.perf_counter()
        vectors: list[list[float]] = []
        size = self.config.embed_batch_size
        for i in range(0, len(texts), size):
            batch = texts[i : i + size]
            resp = self._call(
                model,
                lambda b=batch: self._client.embed(
                    model=model, input=b, keep_alive=self.config.keep_alive
                ),
            )
            metrics.attempts += 1
            metrics.prompt_tokens += getattr(resp, "prompt_eval_count", None) or 0
            metrics.load_s += (getattr(resp, "load_duration", None) or 0) / NS
            vectors.extend([list(v) for v in resp.embeddings])
        if len(vectors) != len(texts):
            raise LLMError(f"Ollama devolvió {len(vectors)} embeddings para {len(texts)} textos")
        metrics.latency_s = time.perf_counter() - started
        self._emit(metrics)
        return vectors

    # ------------------------------------------------------------------ gestión de modelos

    def installed_models(self) -> list[Any]:
        """Equivalente a `ollama list` (objetos con .model y .size)."""
        return [m for m in self._call(self.model or "?", self._client.list).models if m.model]

    def list_models(self) -> list[str]:
        return sorted(m.model for m in self.installed_models())

    def capabilities(self, model: str) -> list[str]:
        resp = self._call(model, lambda: self._client.show(model))
        return list(getattr(resp, "capabilities", None) or [])

    def ps(self) -> list[Any]:
        return list(self._call(self.model or "?", self._client.ps).models)

    def unload(self, model: str) -> None:
        """Descarga el modelo de la GPU (keep_alive=0)."""
        self._call(
            model, lambda: self._client.generate(model=model, prompt="", keep_alive=0)
        )
