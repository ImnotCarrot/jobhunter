"""Capa de acceso al LLM local (Ollama): salida estructurada, texto, embeddings, caché y cola."""

from jobhunter.llm.base import CallMetrics, LLMClient
from jobhunter.llm.errors import (
    LLMError,
    LLMNotConfiguredError,
    LLMTimeoutError,
    ModelNotFoundError,
    OllamaUnavailableError,
    StructuredOutputError,
)

__all__ = [
    "CallMetrics",
    "LLMClient",
    "LLMError",
    "LLMNotConfiguredError",
    "LLMTimeoutError",
    "ModelNotFoundError",
    "OllamaUnavailableError",
    "StructuredOutputError",
]
