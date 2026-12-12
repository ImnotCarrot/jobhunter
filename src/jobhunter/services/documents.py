"""Ficheros generados por oferta (`data/output/{job_id}/`): rutas, informes y diff."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jobhunter.config import get_paths

FILES = {
    "cv_pdf": "cv.pdf",
    "cv_json": "cv.json",
    "cv_diff": "cv_diff.md",
    "cv_report": "report.json",
    "letter_md": "letter.md",
    "letter_pdf": "letter.pdf",
    "letter_docx": "letter.docx",
    "letter_report": "letter_report.json",
}


@dataclass(frozen=True)
class OutputFiles:
    job_id: int
    folder: Path
    present: dict[str, Path]

    def get(self, key: str) -> Path | None:
        return self.present.get(key)


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def output_dir(job_id: int, data_dir: Path | None = None) -> Path:
    return (data_dir or get_paths().data_dir) / "output" / str(job_id)


def output_files(job_id: int, data_dir: Path | None = None) -> OutputFiles:
    folder = output_dir(job_id, data_dir)
    present = {k: folder / n for k, n in FILES.items() if (folder / n).is_file()}
    return OutputFiles(job_id, folder, present)


def _read_json(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_reports(job_id: int, data_dir: Path | None = None) -> dict[str, dict[str, Any] | None]:
    """{'cv': report.json, 'letter': letter_report.json} (None si no existen)."""
    f = output_files(job_id, data_dir)
    return {"cv": _read_json(f.get("cv_report")), "letter": _read_json(f.get("letter_report"))}


def read_diff(job_id: int, data_dir: Path | None = None) -> str:
    p = output_files(job_id, data_dir).get("cv_diff")
    return p.read_text(encoding="utf-8") if p else ""
