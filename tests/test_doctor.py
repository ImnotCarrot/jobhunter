from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from jobhunter.config import AppConfig, Paths
from jobhunter.doctor import (
    DoctorContext,
    Status,
    check_app_config,
    check_database,
    check_embedding_model,
    check_generation_model,
    check_gpu,
    check_ollama,
    check_python,
    run_checks,
)

HOST = "http://localhost:11434"
ROOT = Path(__file__).resolve().parents[1]
GB = 1024**3


def _paths(tmp_path: Path, config_dir: Path | None = None) -> Paths:
    return Paths(
        root=ROOT,
        config_dir=config_dir or tmp_path / "config",
        data_dir=tmp_path / "data",
        log_dir=tmp_path / "data" / "logs",
        db_url=f"sqlite:///{(tmp_path / 'data' / 'jh.db').as_posix()}",
    )


def _ctx(tmp_path: Path, generation_model: str = "qwen3.6:27b") -> DoctorContext:
    app = AppConfig.model_validate({"llm": {"host": HOST, "generation_model": generation_model}})
    return DoctorContext(paths=_paths(tmp_path), app=app)


def _tags(*names: str) -> dict:
    return {"models": [{"name": n, "model": n} for n in names]}


def _ps(model: str, size: int, vram: int) -> dict:
    return {"models": [{"name": model, "model": model, "size": size, "size_vram": vram}]}


def test_python_check() -> None:
    ctx = DoctorContext(paths=_paths(Path(".")))
    assert check_python(ctx).status is Status.OK


def test_app_config_check_reports_fix(tmp_path: Path, config_dir: Path) -> None:
    ctx = DoctorContext(paths=_paths(tmp_path, config_dir))
    assert check_app_config(ctx).status is Status.OK
    (config_dir / "app.yaml").unlink()
    result = check_app_config(ctx)
    assert result.status is Status.FAIL
    assert "app.example.yaml" in result.fix


def test_database_check_unmigrated_then_ok(tmp_path: Path) -> None:
    from jobhunter.db.migrate import upgrade_head

    ctx = _ctx(tmp_path)
    result = check_database(ctx)
    assert result.status is Status.FAIL
    assert "db upgrade" in result.fix
    upgrade_head(ctx.paths.db_url, ROOT)
    assert check_database(ctx).status is Status.OK


@respx.mock
def test_ollama_unreachable_skips_dependents(tmp_path: Path) -> None:
    respx.get(f"{HOST}/api/tags").mock(side_effect=httpx.ConnectError("refused"))
    ctx = _ctx(tmp_path)
    results = run_checks(ctx, [check_ollama, check_generation_model, check_gpu])
    assert [r.status for r in results] == [Status.FAIL, Status.SKIP, Status.SKIP]
    assert "ollama serve" in results[0].fix


@respx.mock
def test_models_missing_and_unset(tmp_path: Path) -> None:
    respx.get(f"{HOST}/api/tags").mock(return_value=httpx.Response(200, json=_tags("x:1")))
    ctx = _ctx(tmp_path, generation_model="")
    check_ollama(ctx)
    gen = check_generation_model(ctx)
    assert gen.status is Status.FAIL and "x:1" in gen.fix
    emb = check_embedding_model(ctx)
    assert emb.status is Status.FAIL and "ollama pull bge-m3" in emb.fix


@respx.mock
def test_embedding_tag_latest_is_normalized(tmp_path: Path) -> None:
    respx.get(f"{HOST}/api/tags").mock(
        return_value=httpx.Response(200, json=_tags("bge-m3:latest"))
    )
    ctx = _ctx(tmp_path)
    check_ollama(ctx)
    assert check_embedding_model(ctx).status is Status.OK


@pytest.mark.parametrize(
    ("vram", "expected"),
    [(17 * GB, Status.OK), (8 * GB, Status.WARN), (0, Status.FAIL)],
)
@respx.mock
def test_gpu_check(tmp_path: Path, vram: int, expected: Status) -> None:
    model = "qwen3.6:27b"
    respx.get(f"{HOST}/api/tags").mock(return_value=httpx.Response(200, json=_tags(model)))
    gen = respx.post(f"{HOST}/api/generate").mock(
        return_value=httpx.Response(200, json={"model": model, "response": "o", "done": True})
    )
    respx.get(f"{HOST}/api/ps").mock(
        return_value=httpx.Response(200, json=_ps(model, 17 * GB, vram))
    )
    ctx = _ctx(tmp_path)
    check_ollama(ctx)
    result = check_gpu(ctx)
    assert result.status is expected
    assert gen.called
    if expected is Status.FAIL:
        assert "Adrenalin" in result.fix


@respx.mock
def test_gpu_check_falls_back_to_embedding_model(tmp_path: Path) -> None:
    respx.get(f"{HOST}/api/tags").mock(
        return_value=httpx.Response(200, json=_tags("bge-m3:latest"))
    )
    emb = respx.post(f"{HOST}/api/embed").mock(
        return_value=httpx.Response(200, json={"model": "bge-m3", "embeddings": [[0.1]]})
    )
    respx.get(f"{HOST}/api/ps").mock(
        return_value=httpx.Response(200, json=_ps("bge-m3:latest", GB, GB))
    )
    ctx = _ctx(tmp_path, generation_model="")
    check_ollama(ctx)
    assert check_gpu(ctx).status is Status.OK
    assert emb.called


def test_broken_check_does_not_crash(tmp_path: Path) -> None:
    def boom(_ctx: DoctorContext):  # noqa: ANN202
        raise RuntimeError("x")

    results = run_checks(_ctx(tmp_path), [boom])
    assert results[0].status is Status.FAIL


def test_cli_doctor_exit_code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from jobhunter import cli, doctor

    monkeypatch.setattr(doctor, "CHECKS", [check_python])
    monkeypatch.setenv("JOBHUNTER_HOME", str(tmp_path))
    result = CliRunner().invoke(cli.app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "✓" in result.output
