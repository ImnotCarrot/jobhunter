from pathlib import Path

import pytest

from jobhunter.prompts import PromptError, available_prompts, load_prompt, render_prompt


def _write(d: Path, name: str, content: str) -> None:
    (d / f"{name}.md.j2").write_text(content, encoding="utf-8")


def test_load_returns_text_and_version(tmp_path: Path) -> None:
    _write(tmp_path, "hola", "---\nversion: 3\n---\nHola {{ nombre }}\n")
    text, version = load_prompt("hola", tmp_path)
    assert version == "3"
    assert text == "Hola {{ nombre }}\n"


def test_render(tmp_path: Path) -> None:
    _write(tmp_path, "hola", "---\nversion: 1.2\n---\nHola {{ nombre }}\n")
    r = render_prompt("hola", tmp_path, nombre="Ana")
    assert r.text == "Hola Ana\n"
    assert r.version == "1.2"
    assert r.ref == "hola@1.2"


def test_windows_line_endings(tmp_path: Path) -> None:
    (tmp_path / "crlf.md.j2").write_bytes(b"---\r\nversion: 1\r\n---\r\nok\r\n")
    assert load_prompt("crlf", tmp_path) == ("ok\n", "1")


def test_missing_header(tmp_path: Path) -> None:
    _write(tmp_path, "mal", "Sin cabecera\n")
    with pytest.raises(PromptError, match="cabecera"):
        load_prompt("mal", tmp_path)


def test_missing_version(tmp_path: Path) -> None:
    _write(tmp_path, "mal", "---\nautor: yo\n---\nx\n")
    with pytest.raises(PromptError, match="version"):
        load_prompt("mal", tmp_path)


def test_undefined_variable_is_error(tmp_path: Path) -> None:
    _write(tmp_path, "hola", "---\nversion: 1\n---\nHola {{ nombre }}\n")
    with pytest.raises(PromptError, match="falta una variable"):
        render_prompt("hola", tmp_path)


def test_unknown_prompt() -> None:
    with pytest.raises(PromptError, match="No existe"):
        load_prompt("no_existe")


def test_bundled_prompts_have_versions() -> None:
    names = available_prompts()
    assert {"extract_requirements.system", "extract_requirements.user"} <= set(names)
    for name in names:
        _, version = load_prompt(name)
        assert version


def test_letter_prompts_are_versioned() -> None:
    from jobhunter.letter.generate import prompt_versions

    names = set(available_prompts())
    for task in ("letter_draft", "letter_critique", "letter_revise"):
        assert {f"{task}.system", f"{task}.user"} <= names
    assert prompt_versions().count("@") == 3
