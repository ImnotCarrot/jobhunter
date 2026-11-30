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
