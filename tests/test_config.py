from pathlib import Path

import pytest

from jobhunter.config import ConfigError, get_paths, load_app_config, load_profile


def test_examples_are_valid(config_dir: Path) -> None:
    app = load_app_config(config_dir / "app.yaml")
    assert app.allow_cloud_llm is False
    assert app.llm.num_ctx == 8192
    assert app.output.cv_mode_default == "light"
    profile = load_profile(config_dir / "profile.yaml")
    assert "developer" in profile.search.roles_include


def test_missing_file_suggests_copying_example(config_dir: Path) -> None:
    (config_dir / "app.yaml").unlink()
    with pytest.raises(ConfigError, match=r"copia app\.example\.yaml a app\.yaml"):
        load_app_config(config_dir / "app.yaml")


def test_invalid_yaml_reports_line(config_dir: Path) -> None:
    (config_dir / "app.yaml").write_text("llm:\n  host: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"YAML inválido \(línea \d+"):
        load_app_config(config_dir / "app.yaml")


def test_empty_file(config_dir: Path) -> None:
    (config_dir / "app.yaml").write_text("", encoding="utf-8")
    with pytest.raises(ConfigError, match="está vacío"):
        load_app_config(config_dir / "app.yaml")


def test_unknown_key_is_rejected(config_dir: Path) -> None:
    (config_dir / "app.yaml").write_text("llm:\n  num_ctxx: 4096\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"llm\.num_ctxx: campo desconocido"):
        load_app_config(config_dir / "app.yaml")


def test_weights_must_sum_one(config_dir: Path) -> None:
    (config_dir / "app.yaml").write_text(
        "matching:\n  weights: {skills: 0.9, embedding: 0.9, seniority: 0, location: 0,"
        " language: 0, salary: 0}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="deben sumar 1.0"):
        load_app_config(config_dir / "app.yaml")


def test_out_of_range_value_shows_field(config_dir: Path) -> None:
    (config_dir / "app.yaml").write_text("llm:\n  num_ctx: 10\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"llm\.num_ctx"):
        load_app_config(config_dir / "app.yaml")


def test_profile_errors_do_not_leak_values(config_dir: Path) -> None:
    (config_dir / "profile.yaml").write_text(
        "candidate:\n  full_name: Secret Person\n  languages: secret@example.com\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc_info:
        load_profile(config_dir / "profile.yaml")
    msg = str(exc_info.value)
    assert "candidate.languages" in msg
    assert "secret@example.com" not in msg
    assert "Secret Person" not in msg


def test_db_url_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBHUNTER_DB_URL", "sqlite:///:memory:")
    assert get_paths(tmp_path).db_url == "sqlite:///:memory:"
    monkeypatch.delenv("JOBHUNTER_DB_URL")
    assert get_paths(tmp_path).db_url.endswith("data/jobhunter.db")


def test_llm_defaults_and_think(config_dir: Path) -> None:
    app = load_app_config(config_dir / "app.yaml")
    assert app.llm.max_retries == 2
    assert app.llm.timeout_s == 300
    assert app.llm.think == {"extract_requirements": False}


def test_remote_llm_host_requires_cloud_flag(config_dir: Path) -> None:
    (config_dir / "app.yaml").write_text(
        'llm:\n  host: "https://api.example.com"\n', encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="no es local"):
        load_app_config(config_dir / "app.yaml")
    (config_dir / "app.yaml").write_text(
        'allow_cloud_llm: true\nllm:\n  host: "https://api.example.com"\n', encoding="utf-8"
    )
    assert load_app_config(config_dir / "app.yaml").allow_cloud_llm is True
    (config_dir / "app.yaml").write_text('llm:\n  host: "http://127.0.0.1:11434"\n',
                                         encoding="utf-8")
    assert load_app_config(config_dir / "app.yaml").llm.host == "http://127.0.0.1:11434"
