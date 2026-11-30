"""Construcción del cliente LLM real a partir de la configuración."""

from __future__ import annotations

from jobhunter.config import AppConfig, get_app_config
from jobhunter.llm.cache import LLMCache
from jobhunter.llm.client import OllamaLLMClient


def get_llm_client(
    app_config: AppConfig | None = None,
    *,
    model: str | None = None,
    use_db_cache: bool = True,
    db_url: str | None = None,
) -> OllamaLLMClient:
    from jobhunter.db.session import make_engine, make_sessionmaker

    app = app_config or get_app_config()
    cache = None
    if use_db_cache:
        cache = LLMCache(make_sessionmaker(make_engine(db_url)))
    return OllamaLLMClient(app.llm, cache=cache, model=model)
