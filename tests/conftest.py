from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """Carpeta config/ temporal con copias de los *.example.* del repo."""
    d = tmp_path / "config"
    d.mkdir()
    for name in ("app", "profile"):
        src = ROOT / "config" / f"{name}.example.yaml"
        (d / f"{name}.example.yaml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        (d / f"{name}.yaml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return d


# --------------------------------------------------------------------------- stub de Ollama


class StubOllama:
    """Sustituto de `ollama.Client` para tests: respuestas en cola, registra las llamadas."""

    def __init__(
        self,
        chat: list | None = None,
        models: dict[str, list[str]] | None = None,
        ps_ratio: float = 1.0,
        embed_dim: int = 4,
    ) -> None:
        import ollama

        self._ollama = ollama
        self.chat_queue = list(chat or [])
        self.chat_calls: list[dict] = []
        self.embed_calls: list[dict] = []
        self.generate_calls: list[dict] = []
        # modelo -> capacidades
        self.models = models or {"qwen-test:7b": ["completion"], "embed-test:latest": ["embedding"]}
        self.ps_ratio = ps_ratio
        self.embed_dim = embed_dim
        self.default_chat = None  # callable(kwargs) -> str|Exception cuando la cola está vacía
        self.loaded: str | None = None

    def chat(self, **kw):
        self.chat_calls.append(kw)
        self.loaded = kw["model"]
        if self.chat_queue:
            item = self.chat_queue.pop(0)
        elif self.default_chat is not None:
            item = self.default_chat(kw)
        else:
            raise AssertionError("StubOllama: cola de chat vacía")
        if isinstance(item, Exception):
            raise item
        return self._ollama.ChatResponse(
            model=kw["model"],
            message=self._ollama.Message(role="assistant", content=item),
            prompt_eval_count=100,
            eval_count=50,
            eval_duration=500_000_000,  # 0,5 s -> 100 tok/s
            load_duration=10_000_000,
        )

    def embed(self, **kw):
        self.embed_calls.append(kw)
        inputs = kw["input"]
        return self._ollama.EmbedResponse(
            model=kw["model"],
            embeddings=[[float(len(t))] * self.embed_dim for t in inputs],
            prompt_eval_count=len(inputs),
        )

    def list(self):
        return self._ollama.ListResponse(
            models=[{"model": m, "size": 10 * 1024**3} for m in self.models]
        )

    def show(self, model):
        if model not in self.models:
            raise self._ollama.ResponseError("model not found", 404)
        return self._ollama.ShowResponse(capabilities=self.models[model], model_info={})

    def ps(self):
        size = 10 * 1024**3
        running = []
        if self.loaded:
            running.append(
                {"model": self.loaded, "size": size, "size_vram": int(size * self.ps_ratio)}
            )
        return self._ollama.ProcessResponse(models=running)

    def generate(self, **kw):
        self.generate_calls.append(kw)
        if kw.get("keep_alive") == 0 and self.loaded == kw["model"]:
            self.loaded = None
        return self._ollama.GenerateResponse(model=kw["model"], response="")


@pytest.fixture
def stub_ollama() -> StubOllama:
    return StubOllama()


@pytest.fixture
def llm_config():
    from jobhunter.config import LLMConfig

    return LLMConfig(
        generation_model="qwen-test:7b", embedding_model="embed-test", num_ctx=4096,
        temperature_extract=0.1, temperature_write=0.7, keep_alive="5m", max_retries=2,
        embed_batch_size=32, think={"fit_summary": True},
    )  # fmt: skip


@pytest.fixture
def sqlite_sessionmaker():
    """BD SQLite en memoria con el esquema completo."""
    from sqlalchemy.pool import StaticPool

    import jobhunter.db.models  # noqa: F401  (registra las tablas)
    from jobhunter.db.base import Base
    from jobhunter.db.session import make_engine, make_sessionmaker

    engine = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield make_sessionmaker(engine)
    engine.dispose()


# --------------------------------------------------------------------------- CV (Fase 5)

EXAMPLE_CV = ROOT / "tests" / "fixtures" / "master_cv.example.yaml"


def chromium_available() -> bool:
    """True si Playwright puede abrir Chromium (los tests de render se saltan si no)."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
    except Exception:  # noqa: BLE001
        return False
    return True


@pytest.fixture(scope="session")
def aliases():
    from jobhunter.cv.aliases import TechAliases

    return TechAliases.load()


def load_example_cv(aliases, mutate=None):
    """CV maestro ficticio de ejemplo (opcionalmente modificado) + facts."""
    import yaml

    from jobhunter.cv.facts import build_facts
    from jobhunter.cv.schema import parse_master_cv

    data = yaml.safe_load(EXAMPLE_CV.read_text(encoding="utf-8"))
    if mutate:
        mutate(data)
    cv = parse_master_cv(data, aliases)
    return cv, build_facts(cv, aliases)


@pytest.fixture
def example_cv(aliases):
    return load_example_cv(aliases)
