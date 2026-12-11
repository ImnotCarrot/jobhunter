"""Iconos vectoriales propios (`assets/icons/*.svg`, trazo `currentColor`) e icono de la app."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from jobhunter.ui import theme

ICON_DIR = Path(__file__).with_name("assets") / "icons"


@lru_cache(maxsize=256)
def icon(name: str, color: str = theme.TEXT_BODY) -> QIcon:
    svg = (ICON_DIR / f"{name}.svg").read_text(encoding="utf-8").replace("currentColor", color)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    result = QIcon()
    for size in (16, 20, 24, 32, 48):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(p)
        p.end()
        result.addPixmap(pm)
    return result


APP_ICO = Path(__file__).with_name("assets") / "jobhunter.ico"


def make_app_icon() -> QIcon:
    """Icono de la app (maletín sobre fondo índigo), leído de `assets/jobhunter.ico`."""
    return QIcon(str(APP_ICO))
