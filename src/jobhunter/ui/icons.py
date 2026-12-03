"""Iconos vectoriales propios (`assets/icons/*.svg`, trazo `currentColor`) e icono de la app."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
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


def make_app_icon() -> QIcon:
    """Icono de la app dibujado por código: maletín sobre fondo índigo, en varios tamaños."""
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        u = size / 64
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.PRIMARY))
        p.drawRoundedRect(QRectF(2 * u, 2 * u, 60 * u, 60 * u), 14 * u, 14 * u)
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(14 * u, 24 * u, 36 * u, 26 * u), 5 * u, 5 * u)  # cuerpo
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#ffffff"), 4 * u))
        p.drawRoundedRect(QRectF(24 * u, 15 * u, 16 * u, 11 * u), 3 * u, 3 * u)  # asa
        p.setPen(QPen(QColor(theme.PRIMARY), 2.5 * u))
        p.drawLine(QPointF(14 * u, 35 * u), QPointF(50 * u, 35 * u))
        p.end()
        result.addPixmap(pm)
    return result
