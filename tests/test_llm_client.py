import json
import logging

import httpx
import ollama
import pytest
from pydantic import BaseModel

from jobhunter.llm.base import LLMClient
from jobhunter.llm.cache import LLMCache
from jobhunter.llm.client import OllamaLLMClient, output_json_schema
from jobhunter.llm.errors import (
    LLMNotConfiguredError,
    LLMTimeoutError,
    ModelNotFoundError,
    OllamaUnavailableError,
    StructuredOutputError,
)


class Item(BaseModel):
    name: str
    qty: int
    tags: list[str] = []


GOOD = json.dumps({"name": "x", "qty": 2, "tags": []})


def _client(cfg, stub, **kw) -> OllamaLLMClient:
    return OllamaLLMClient(cfg, ollama_client=stub, **kw)


def test_satisfies_protocol(llm_config, stub_ollama) -> None:
    assert isinstance(_client(llm_config, stub_ollama), LLMClient)


def test_structured_first_try_uses_config(llm_config, stub_ollama) -> None:
    stub_ollama.chat_queue = [GOOD]
    c = _client(llm_config, stub_ollama)
    out = c.generate_structured(Item, "sys", "usr", task="extract_requirements")
    assert out == Item(name="x", qty=2)
    call = stub_ollama.chat_calls[0]
    assert call["model"] == "qwen-test:7b"
    assert call["format"] == output_json_schema(Item)
    assert call["options"] == {"num_ctx": 4096, "temperature": 0.1}
    assert call["keep_alive"] == "5m"
    assert call["think"] is False
    assert call["messages"][0] == {"role": "system", "content": "sys"}
    m = c.last_metrics
    assert m.valid_first_try and m.attempts == 1 and m.ok
    assert m.prompt_tokens == 100 and m.completion_tokens == 50
    assert m.tokens_per_s == pytest.approx(100)


def test_schema_marks_defaults_as_required() -> None:
    assert output_json_schema(Item)["required"] == ["name", "qty", "tags"]
    # el modelo Pydantic sigue aceptando que falte (validación local tolerante)
    assert "tags" not in Item.model_json_schema().get("required", [])


def test_retry_with_validation_feedback(llm_config, stub_ollama) -> None:
    stub_ollama.chat_queue = ['{"name": "x", "qty": "muchos"}', GOOD]
    c = _client(llm_config, stub_ollama)
    out = c.generate_structured(Item, "sys", "usr", task="t")
    assert out.qty == 2
    second = stub_ollama.chat_calls[1]["messages"]
    assert second[2] == {"role": "assistant", "content": '{"name": "x", "qty": "muchos"}'}
    assert second[3]["role"] == "user" and "qty" in second[3]["content"]
    m = c.last_metrics
    assert m.attempts == 2 and not m.valid_first_try and m.ok
    assert m.completion_tokens == 100  # suma de los dos intentos


def test_gives_up_after_max_retries(llm_config, stub_ollama) -> None:
    stub_ollama.chat_queue = ["no json", "{}", "[]"]
    c = _client(llm_config, stub_ollama)
    with pytest.raises(StructuredOutputError, match=r"Item válido tras 3 intento"):
        c.generate_structured(Item, "sys", "usr", task="t")
    assert len(stub_ollama.chat_calls) == 3
    assert c.last_metrics.ok is False


def test_explicit_temperature_and_think_per_task(llm_config, stub_ollama) -> None:
    stub_ollama.chat_queue = ["Hola", "Adiós"]
    c = _client(llm_config, stub_ollama)
    assert c.generate_text("s", "u", task="fit_summary") == "Hola"
    call = stub_ollama.chat_calls[0]
    assert call["think"] is True  # config.think["fit_summary"]
    assert call["format"] is None
    assert call["options"]["temperature"] == 0.7
    c.generate_text("s", "u", task="cover_letter", temperature=0.3, think=False)
    call = stub_ollama.chat_calls[1]
    assert call["think"] is False and call["options"]["temperature"] == 0.3


def test_model_override(llm_config, stub_ollama) -> None:
    stub_ollama.chat_queue = ["ok"]
    _client(llm_config, stub_ollama, model="otro:1b").generate_text("s", "u", task="t")
    assert stub_ollama.chat_calls[0]["model"] == "otro:1b"


def test_missing_generation_model(llm_config, stub_ollama) -> None:
    cfg = llm_config.model_copy(update={"generation_model": ""})
    with pytest.raises(LLMNotConfiguredError, match="llm models"):
        _client(cfg, stub_ollama).generate_text("s", "u", task="t")


@pytest.mark.parametrize(
    ("exc", "expected", "match"),
    [
        (ConnectionError("Failed to connect"), OllamaUnavailableError, "ollama serve"),
        (httpx.ConnectError("refused"), OllamaUnavailableError, "localhost:11434"),
        (httpx.ReadTimeout("slow"), LLMTimeoutError, "superó 300 s"),
        (ollama.ResponseError("model not found", 404), ModelNotFoundError, "ollama pull"),
    ],
)
def test_errors_are_translated(llm_config, stub_ollama, exc, expected, match) -> None:
    stub_ollama.chat_queue = [exc]
    with pytest.raises(expected, match=match):
        _client(llm_config, stub_ollama).generate_text("s", "u", task="t")


def test_model_not_found_lists_available(llm_config, stub_ollama) -> None:
    stub_ollama.chat_queue = [ollama.ResponseError("not found", 404)]
    with pytest.raises(ModelNotFoundError, match="embed-test:latest"):
        _client(llm_config, stub_ollama).generate_text("s", "u", task="t")


def test_embed_batches(llm_config, stub_ollama) -> None:
    texts = [f"t{i}" for i in range(70)]
    vecs = _client(llm_config, stub_ollama).embed(texts)
    assert len(vecs) == 70
    assert [len(c["input"]) for c in stub_ollama.embed_calls] == [32, 32, 6]
    assert all(c["model"] == "embed-test" for c in stub_ollama.embed_calls)
    assert stub_ollama.embed_calls[0]["keep_alive"] == "5m"


def test_metrics_log_has_no_content(llm_config, stub_ollama, caplog) -> None:
    stub_ollama.chat_queue = [json.dumps({"name": "SECRETO-NOMBRE", "qty": 1, "tags": []})]
    received = []
    c = _client(llm_config, stub_ollama)
    c.on_metrics.append(received.append)
    with caplog.at_level(logging.INFO):
        c.generate_structured(Item, "PROMPT-SECRETO", "USER-SECRETO", task="t")
    assert len(received) == 1
    text = caplog.text + json.dumps(received[0].as_log())
    for secret in ("SECRETO-NOMBRE", "PROMPT-SECRETO", "USER-SECRETO"):
        assert secret not in text


def test_cache_hit_skips_ollama(llm_config, stub_ollama, sqlite_sessionmaker) -> None:
    cache = LLMCache(sqlite_sessionmaker)
    stub_ollama.chat_queue = [GOOD]
    c = _client(llm_config, stub_ollama, cache=cache)
    first = c.generate_structured(Item, "s", "u", task="t")
    second = c.generate_structured(Item, "s", "u", task="t")
    assert first == second
    assert len(stub_ollama.chat_calls) == 1
    assert c.last_metrics.cached
    # use_cache=False fuerza la llamada
    stub_ollama.chat_queue = [GOOD]
    c.generate_structured(Item, "s", "u", task="t", use_cache=False)
    assert len(stub_ollama.chat_calls) == 2


def test_cache_key_depends_on_prompt_model_and_temperature(
    llm_config, stub_ollama, sqlite_sessionmaker
) -> None:
    cache = LLMCache(sqlite_sessionmaker)
    stub_ollama.default_chat = lambda _kw: GOOD
    c = _client(llm_config, stub_ollama, cache=cache)
    c.generate_structured(Item, "s", "u", task="t")
    c.generate_structured(Item, "s", "u2", task="t")
    c.generate_structured(Item, "s", "u", task="t", temperature=0.9)
    _client(llm_config, stub_ollama, cache=cache, model="otro:1b").generate_structured(
        Item, "s", "u", task="t"
    )
    assert len(stub_ollama.chat_calls) == 4


def test_invalid_responses_are_not_cached(llm_config, stub_ollama, sqlite_sessionmaker) -> None:
    cache = LLMCache(sqlite_sessionmaker)
    stub_ollama.chat_queue = ["x", "x", "x"]
    c = _client(llm_config, stub_ollama, cache=cache)
    with pytest.raises(StructuredOutputError):
        c.generate_structured(Item, "s", "u", task="t")
    stub_ollama.chat_queue = [GOOD]
    assert c.generate_structured(Item, "s", "u", task="t").qty == 2


def test_text_cache(llm_config, stub_ollama, sqlite_sessionmaker) -> None:
    c = _client(llm_config, stub_ollama, cache=LLMCache(sqlite_sessionmaker))
    stub_ollama.chat_queue = ["texto"]
    assert c.generate_text("s", "u", task="t") == "texto"
    assert c.generate_text("s", "u", task="t") == "texto"
    assert len(stub_ollama.chat_calls) == 1


def test_unload_and_ps(llm_config, stub_ollama) -> None:
    stub_ollama.chat_queue = ["ok"]
    c = _client(llm_config, stub_ollama)
    c.generate_text("s", "u", task="t")
    assert [p.model for p in c.ps()] == ["qwen-test:7b"]
    c.unload("qwen-test:7b")
    assert c.ps() == []
    assert stub_ollama.generate_calls[0]["keep_alive"] == 0
