import pytest
import yaml

from jobhunter.config import ConfigError, load_app_config, load_profile
from jobhunter.services import settings as st


def test_set_generation_model_keeps_comments(config_dir) -> None:
    app = config_dir / "app.yaml"
    before = app.read_text(encoding="utf-8")
    comments = [ln for ln in before.splitlines() if ln.strip().startswith("#")]
    cfg = st.set_generation_model("qwen-test:7b", path=app)
    assert cfg.llm.generation_model == "qwen-test:7b"
    after = app.read_text(encoding="utf-8")
    assert all(c in after for c in comments)
    assert load_app_config(app).llm.generation_model == "qwen-test:7b"
    assert (config_dir / "app.yaml.bak").read_text(encoding="utf-8") == before
    with pytest.raises(ConfigError):
        st.set_generation_model("  ", path=app)


def test_profile_text_validation_hides_values(config_dir) -> None:
    prof = config_dir / "profile.yaml"
    text = st.read_profile_text(prof)
    assert st.check_profile_text(text)
    bad = text + "\nsecreto_extra: 600123123\n"
    with pytest.raises(ConfigError) as exc:
        st.save_profile_text(bad, path=prof)
    assert "600123123" not in str(exc.value) and "secreto_extra" in str(exc.value)
    with pytest.raises(ConfigError, match="YAML inválido"):
        st.check_profile_text("a: [1,\n")
    assert prof.read_text(encoding="utf-8") == text  # no se escribió nada


def test_save_profile_data_merges_and_keeps_comments(config_dir) -> None:
    prof = config_dir / "profile.yaml"
    prof.write_text(
        "# mi perfil\ncandidate:\n  full_name: Ana  # nombre\nsearch:\n"
        "  roles_include: [backend]\n  max_years_required: 1\n",
        encoding="utf-8",
    )
    data = load_profile(prof).model_dump()
    data["search"]["max_years_required"] = 2
    data["search"]["stack_preferred"] = ["Python"]
    st.save_profile_data(data, path=prof)
    text = prof.read_text(encoding="utf-8")
    assert "# mi perfil" in text and "# nombre" in text
    loaded = load_profile(prof)
    assert loaded.search.max_years_required == 2 and loaded.search.stack_preferred == ["Python"]
    assert "email" not in yaml.safe_load(text)["candidate"]  # vacíos no se añaden
    data["search"]["max_years_required"] = -1
    with pytest.raises(ConfigError):
        st.save_profile_data(data, path=prof)


def test_list_models_uses_ollama(monkeypatch, stub_ollama) -> None:
    import ollama

    from jobhunter.config import AppConfig

    monkeypatch.setattr(ollama, "Client", lambda *a, **k: stub_ollama)
    by = {m.name: m for m in st.list_models(AppConfig())}
    assert by["qwen-test:7b"].generates and not by["qwen-test:7b"].embeds
    assert by["embed-test:latest"].embeds
