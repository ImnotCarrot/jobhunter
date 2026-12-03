"""Iconos vectoriales propios (`assets/icons/*.svg`, trazo `currentColor`) e icono de la app."""

from __future__ import annotations

import struct
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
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


APP_ICO = Path(__file__).with_name("assets") / "jobhunter.ico"
APP_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def _app_pixmap(size: int) -> QPixmap:
    """Maletín sobre fondo índigo."""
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
    return pm


def make_app_icon() -> QIcon:
    """Icono de la app dibujado por código, en varios tamaños."""
    result = QIcon()
    for size in APP_ICON_SIZES:
        result.addPixmap(_app_pixmap(size))
    return result


def write_app_ico(path: Path = APP_ICO) -> Path:
    """Exporta el icono de la app a `.ico` (entradas PNG) para el acceso directo de Windows.

    Requiere una QGuiApplication. Regenerar si cambia el dibujo.
    """
    images: list[bytes] = []
    for size in APP_ICON_SIZES:
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        _app_pixmap(size).save(buf, "PNG")
        buf.close()
        images.append(bytes(data.data()))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, png in zip(APP_ICON_SIZES, images, strict=True):
        side = size % 256  # en el formato ICO, 0 significa 256
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + entries + b"".join(images))
    return path
