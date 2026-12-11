import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

# Qt sin pantalla para pytest-qt (debe fijarse antes de crear ninguna QApplication).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_learned_weights(monkeypatch):
    """Los tests no leen el data/learned_weights.json real del usuario."""
    monkeypatch.setattr("jobhunter.services.ranking._learned_matching", lambda m: m)


@pytest.fixture(autouse=True)
def _no_real_log(monkeypatch, tmp_path):
    """Ningún test escribe en el data/logs/ real del usuario (la CLI calcula las rutas desde la
    raíz del repo aunque el test cambie la BD)."""
    import jobhunter.log as jlog

    real = jlog.configure_logging
    real_dir = (ROOT / "data" / "logs").resolve()

    def isolated(*args, log_dir=None, **kwargs):
        if log_dir is not None and Path(log_dir).resolve() == real_dir:
            log_dir = tmp_path / "logs"
        return real(*args, log_dir=log_dir, **kwargs)

    for target in ("jobhunter.log", "jobhunter.cli", "jobhunter.ui.app"):
        monkeypatch.setattr(f"{target}.configure_logging", isolated, raising=False)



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


# --------------------------------------------------------------------------- UI (Fase 7)


@pytest.fixture
def ui_env(qtbot, sqlite_sessionmaker, config_dir, tmp_path):
    """Contexto de la interfaz sobre BD en memoria, config temporal y servicios reales.

    Lo pesado (LLM, red, Chromium) se sustituye en cada test sobre `ctx.backend`.
    """
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings

    from jobhunter.config import AppConfig, Paths
    from jobhunter.db.models import Job, RemoteType, Seniority
    from jobhunter.ui.backend import Backend
    from jobhunter.ui.common import AppContext, Bus
    from jobhunter.ui.worker import TaskRunner

    data_dir = tmp_path / "data"
    (data_dir / "output").mkdir(parents=True)
    paths = Paths(root=tmp_path, config_dir=config_dir, data_dir=data_dir,
                  log_dir=data_dir / "logs", db_url="sqlite://")  # fmt: skip
    now = datetime.now(UTC)
    with sqlite_sessionmaker() as s:
        s.add_all([
            Job(source="greenhouse", external_id="1", url="https://example.com/1",
                title="Junior Python Developer", company="Acme", location="Madrid",
                remote_type=RemoteType.REMOTE, seniority=Seniority.JUNIOR, score=80.0,
                description_text="Buscamos junior con Python.", first_seen_at=now,
                score_breakdown={"score": 80.0, "excluded": [], "summary": "Cubres 2/3",
                                 "components": {"skills": {"value": 0.8, "weight": 0.35,
                                                           "text": "Python cubierto"}},
                                 "must_have": {"have": ["Python"], "missing": ["AWS"]},
                                 "nice_to_have": {}}),
            Job(source="lever", external_id="2", url="https://example.com/2",
                title="Backend Intern", company="Globex", location="Remoto",
                remote_type=RemoteType.HYBRID, seniority=Seniority.UNKNOWN, score=60.0,
                description_text="Prácticas.", first_seen_at=now - timedelta(days=5)),
            Job(source="greenhouse", external_id="3", url="https://example.com/3",
                title="QA Trainee", company="Initech", remote_type=RemoteType.ONSITE,
                seniority=Seniority.JUNIOR, score=None, first_seen_at=now - timedelta(days=40)),
        ])  # fmt: skip
        s.commit()
    app_cfg = AppConfig.model_validate(
        {"collection": {"enabled_sources": ["manual", "greenhouse", "lever"]}})
    backend = Backend(sqlite_sessionmaker, app_cfg, paths, llm_factory=lambda cfg: None)
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    ctx = AppContext(backend, TaskRunner(), settings, Bus())
    ctx.last_session = now - timedelta(days=1)
    yield SimpleNamespace(ctx=ctx, backend=backend, sf=sqlite_sessionmaker, paths=paths,
                          data_dir=data_dir, qtbot=qtbot)
    ctx.runner.wait(5000)


def make_pdf(path: Path, text: str = "hola") -> None:
    import pymupdf

    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), text)
        doc.save(str(path))


def patch_cli(monkeypatch: pytest.MonkeyPatch, name: str, value: object) -> None:
    """Sustituye un helper de `jobhunter.cli.common` en todos los módulos de la CLI que lo usan."""
    import importlib
    import pkgutil

    import jobhunter.cli as cli_pkg

    for info in pkgutil.iter_modules(cli_pkg.__path__):
        module = importlib.import_module(f"jobhunter.cli.{info.name}")
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)


@dataclass
class JobFixture:
    """Oferta de ejemplo de `tests/fixtures/jobs/` (front-matter YAML con lo esperado + texto)."""

    id: str
    text: str
    expected: dict[str, Any]
    noise: bool = False


def load_job_fixtures(jobs_dir: Path) -> list[JobFixture]:
    out = []
    for f in sorted(jobs_dir.glob("*.md")):
        raw = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        end = raw.index("\n---\n", 4)  # empieza por "---\n"
        meta = yaml.safe_load(raw[4:end]) or {}
        text = raw[end + 5 :].strip()
        out.append(JobFixture(meta.get("id", f.stem), text, meta.get("expected") or {},
                              bool(meta.get("noise", False))))  # fmt: skip
    return out
