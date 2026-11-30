"""E/S YAML round-trip (ruamel.yaml): conserva comentarios (`# REVISAR`) y ediciones a mano."""

from __future__ import annotations

import io
import os
import re
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

REVIEW_TAG = "REVISAR"
_REVIEW_RE = re.compile(r"#\s*REVISAR\b")
_PATH_TOKEN_RE = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def make_yaml() -> YAML:
    y = YAML(typ="rt")
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096  # no partir líneas largas (bullets)
    y.allow_unicode = True
    y.preserve_quotes = True
    return y


def load_rt(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return make_yaml().load(fh)


def dumps(data: Any) -> str:
    buf = io.StringIO()
    make_yaml().dump(data, buf)
    return buf.getvalue()


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def to_commented(value: Any) -> Any:
    """dict/list normales -> CommentedMap/CommentedSeq (para poder anotar comentarios)."""
    if isinstance(value, dict):
        cm = CommentedMap()
        for k, v in value.items():
            cm[k] = to_commented(v)
        return cm
    if isinstance(value, list):
        return CommentedSeq([to_commented(v) for v in value])
    return value


def parse_path(path: str) -> list[str | int]:
    """'experience[0].bullets[1].text' -> ['experience', 0, 'bullets', 1, 'text']"""
    tokens: list[str | int] = []
    for name, idx in _PATH_TOKEN_RE.findall(path):
        tokens.append(int(idx) if idx else name)
    return tokens


def add_review_comment(root: Any, path: str, reason: str) -> bool:
    """Añade `# REVISAR: <motivo>` al final de la línea del campo indicado por la ruta.

    Si la ruta no existe tal cual, sube al ancestro más cercano que exista.
    Devuelve False si no se pudo colocar en ningún sitio.
    """
    tokens = parse_path(path)
    while tokens:
        *parents, last = tokens
        node = root
        ok = True
        for t in parents:
            try:
                node = node[t]
            except (KeyError, IndexError, TypeError):
                ok = False
                break
        if ok and isinstance(node, CommentedMap | CommentedSeq):
            exists = (
                last in node if isinstance(node, CommentedMap)
                else isinstance(last, int) and last < len(node)
            )  # fmt: skip
            if exists:
                comment = f"{REVIEW_TAG}: {reason}"
                prev = _existing_eol_comment(node, last)
                if prev and comment in prev:
                    return True
                if prev:
                    comment = prev.lstrip("# ").rstrip() + " | " + comment
                node.yaml_add_eol_comment(comment, last)
                return True
        tokens = tokens[:-1]
    return False


def _existing_eol_comment(node: CommentedMap | CommentedSeq, key: Any) -> str | None:
    items = node.ca.items.get(key)
    if not items:
        return None
    tok = items[2] if isinstance(node, CommentedMap) else items[0]
    return tok.value.strip() if tok is not None and hasattr(tok, "value") else None


def count_review_marks(text: str) -> list[int]:
    """Números de línea (1-based) con un `# REVISAR` pendiente."""
    return [i for i, line in enumerate(text.splitlines(), 1) if _REVIEW_RE.search(line)]
