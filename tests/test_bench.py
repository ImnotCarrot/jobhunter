import json
import shutil
from pathlib import Path

import pytest
from conftest import StubOllama
from typer.testing import CliRunner

from jobhunter.llm.bench import (
    BenchError,
    load_job_fixtures,
    render_markdown,
    run_bench,
    score_fields,
    skill_grounded,
    skill_recalled,
    write_report,
)
from jobhunter.pipeline.requirements import JobRequirements

FIXTURES = Path(__file__).parent / "fixtures"


def _answer(kw: dict) -> str:
    if kw["format"] is None:
        return "Resumen de encaje de prueba."
    return json.dumps(
        {
            "title": "Dev", "seniority": "junior", "min_years_experience": None,
            "must_have_skills": ["Python", "Kubernetes Inventado"], "nice_to_have_skills": [],
            "spoken_languages": [], "remote_type": "remote", "location": None,
            "salary_min": None, "salary_max": None, "salary_currency": None,
            "offer_language": "es", "key_responsibilities": [],
        }
    )  # fmt: skip


def _stub(**kw) -> StubOllama:
    stub = StubOllama(
        models={
            "gen-a:7b": ["completion", "thinking"],
            "gen-b:3b": ["completion"],
            "embed-test:latest": ["embedding"],
        },
        **kw,
    )
    stub.default_chat = _answer
    return stub


def _run(llm_config, stub, models, **kw):
    return run_bench(
        llm_config, models=models, jobs_dir=FIXTURES / "jobs",
        cv_path=FIXTURES / "master_cv.example.yaml", ollama_client=stub, **kw,
    )  # fmt: skip


def test_bench_end_to_end(llm_config, tmp_path: Path) -> None:
    stub = _stub()
    report = _run(llm_config, stub, None)
    # autoselección: solo modelos de generación, nunca el de embeddings
    assert [r.model for r in report.results] == ["gen-a:7b", "gen-b:3b"]
    a, b = report.results
    assert len(a.extractions) == 10
    s = a.summary()
    assert s["valid_first_pct"] == 100
    assert 0 < s["grounded_pct"] < 100  # "Kubernetes Inventado" no aparece en las ofertas
    assert s["tokens_per_s"] == pytest.approx(100)
    assert a.vram_ratio == pytest.approx(1.0)
    # thinking solo se prueba en el modelo que lo soporta: 2 ofertas × (off, on) / (off)
    assert [w.think for w in a.writing] == [False, True, False, True]
    assert [w.think for w in b.writing] == [False, False]
    # se descarga el modelo anterior antes de cargar el siguiente
    assert stub.generate_calls[0]["model"] == "gen-a:7b"
    assert stub.generate_calls[0]["keep_alive"] == 0
    md, js = write_report(report, tmp_path)
    text = md.read_text(encoding="utf-8")
    assert "| `gen-a:7b` |" in text and "Kubernetes Inventado" in text
    assert "Puntuación (1–5)" in text
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["results"][0]["summary"]["valid_first_pct"] == 100


def test_bench_counts_retries_and_failures(llm_config) -> None:
    stub = _stub()
    # primera oferta: inválido y luego válido; segunda: inválido 3 veces
    good = _answer({"format": {}})
    stub.chat_queue = ["ok", "{}", good, "x", "x", "x"]
    report = _run(llm_config, stub, ["gen-b:3b"], writing=False)
    s = report.results[0].summary()
    assert s["valid_first_pct"] == pytest.approx(80)
    assert s["valid_final_pct"] == pytest.approx(90)
    assert report.results[0].writing == []


def test_bench_rejects_unknown_model(llm_config) -> None:
    with pytest.raises(BenchError, match=r"no instalados: nope:1b.*gen-a:7b"):
        _run(llm_config, _stub(), ["nope:1b"])


def test_bench_accepts_tag_without_latest(llm_config) -> None:
    stub = _stub()
    stub.models = {"solo:latest": ["completion"]}
    report = _run(llm_config, stub, ["solo"], writing=False)
    assert report.results[0].model == "solo:latest"


def test_bench_reports_cpu_offload(llm_config) -> None:
    report = _run(llm_config, _stub(ps_ratio=0.5), ["gen-b:3b"], writing=False)
    assert report.results[0].vram_ratio == pytest.approx(0.5)
    assert "50% de 10.0 GB" in render_markdown(report)


def test_scoring_helpers() -> None:
    text = "Buscamos experiencia con PostgreSQL, Django REST Framework y Git."
    assert skill_grounded("postgresql", text)
    assert skill_grounded("Django REST Framework", text)
    assert not skill_grounded("Kubernetes", text)
    assert skill_recalled("Spring Boot", ["Java", "spring boot"])
    assert skill_recalled("Node.js", ["Node.js (NestJS)"])
    assert not skill_recalled("Kafka", ["Java", "Spring"])
    req = JobRequirements(
        title="x", seniority="junior", remote_type="onsite", offer_language="es",
        min_years_experience=0,
    )  # fmt: skip
    scores = score_fields(
        req, {"seniority": "junior", "remote_type": "remote", "min_years": [None, 0]}
    )
    assert scores == {"seniority": True, "remote_type": False, "min_years": True}


def test_fixture_loader_errors(tmp_path: Path) -> None:
    with pytest.raises(BenchError, match="No hay ofertas"):
        load_job_fixtures(tmp_path)
    (tmp_path / "a.md").write_text("sin front matter", encoding="utf-8")
    with pytest.raises(BenchError, match="front-matter"):
        load_job_fixtures(tmp_path)


def test_cli_bench_unknown_model(monkeypatch, tmp_path: Path) -> None:
    import jobhunter.llm.bench as bench_mod
    from jobhunter.cli import app

    # Independent of the developer's config/app.yaml (absent on a fresh clone and in CI).
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "config").mkdir()
    shutil.copy(root / "config" / "app.example.yaml", tmp_path / "config" / "app.yaml")
    monkeypatch.setenv("JOBHUNTER_HOME", str(tmp_path))

    def fake_run_bench(*_a, **_kw):
        raise BenchError("Modelos no instalados: nope")

    monkeypatch.setattr(bench_mod, "run_bench", fake_run_bench)
    result = CliRunner().invoke(app, ["llm", "bench", "--models", "nope"])
    assert result.exit_code == 1
    assert "Modelos no instalados" in result.output
