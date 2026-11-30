"""Errores de la capa LLM, con mensajes en español y la acción para arreglarlos."""

from __future__ import annotations


class LLMError(Exception):
    """Error base de la capa LLM."""


class OllamaUnavailableError(LLMError):
    def __init__(self, host: str) -> None:
        super().__init__(
            f"Ollama no responde en {host}. Acción: abre la app de Ollama (o ejecuta "
            "`ollama serve`) y comprueba llm.host en config/app.yaml."
        )
        self.host = host


class ModelNotFoundError(LLMError):
    def __init__(self, model: str, available: list[str] | None = None) -> None:
        extra = f" Disponibles: {', '.join(available)}." if available else ""
        super().__init__(
            f"El modelo '{model}' no está descargado en Ollama. Acción: `ollama pull {model}` "
            f"o corrige el tag en config/app.yaml.{extra}"
        )
        self.model = model


class LLMTimeoutError(LLMError):
    def __init__(self, model: str, timeout_s: float) -> None:
        super().__init__(
            f"La llamada a '{model}' superó {timeout_s:.0f} s. Acción: comprueba que el modelo "
            "está en GPU (`jobhunter doctor`), baja llm.num_ctx o sube llm.timeout_s."
        )


class LLMNotConfiguredError(LLMError):
    def __init__(self) -> None:
        super().__init__(
            "llm.generation_model está vacío. Acción: elige un modelo con "
            "`jobhunter llm bench` y ponlo en config/app.yaml."
        )


class StructuredOutputError(LLMError):
    """El modelo no devolvió JSON válido para el esquema tras agotar los reintentos.

    El mensaje solo resume los errores de validación (rutas y tipos), nunca el contenido.
    """

    def __init__(self, schema_name: str, attempts: int, errors: list[str]) -> None:
        summary = "; ".join(errors[:5]) or "respuesta vacía"
        super().__init__(
            f"El modelo no produjo un {schema_name} válido tras {attempts} intento(s): {summary}"
        )
        self.schema_name = schema_name
        self.attempts = attempts
        self.errors = errors
