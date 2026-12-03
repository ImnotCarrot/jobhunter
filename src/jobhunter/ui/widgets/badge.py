"""Pill/badge semántico: como widget (`Badge`) y como pintura para delegates (`paint_pill`)."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from jobhunter.ui import theme


def repolish(w: QWidget) -> None:
    """Reaplica la hoja de estilos tras cambiar una propiedad dinámica."""
    w.style().unpolish(w)
    w.style().polish(w)


class Badge(QLabel):
    def __init__(self, text: str = "", tone: str = "neutral", size: str = "sm",
                 parent: QWidget | None = None) -> None:  # fmt: skip
        super().__init__(text, parent)
        self.setObjectName("badge")
        self.setProperty("size", size)
        self.setProperty("tone", tone)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    @property
    def tone(self) -> str:
        return str(self.property("tone"))

    def set(self, text: str, tone: str | None = None) -> None:
        self.setText(text)
        if tone is not None and tone != self.tone:
            self.setProperty("tone", tone)
            repolish(self)


def pill_width(font: QFont, text: str) -> int:
    return QFontMetrics(font).horizontalAdvance(text) + 18


def paint_pill(p: QPainter, x: float, center_y: float, text: str, tone: str, font: QFont,
               min_width: int = 0) -> float:  # fmt: skip
    """Dibuja un pill centrado verticalmente en `center_y`; devuelve su ancho."""
    bg, fg, border = theme.TONES[tone]
    w = max(pill_width(font, text), min_width)
    h = QFontMetrics(font).height() + 6
    rect = QRectF(x + 0.5, center_y - h / 2, w - 1, h)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(border), 1))
    p.setBrush(QColor(bg))
    p.drawRoundedRect(rect, h / 2, h / 2)
    p.setPen(QColor(fg))
    p.setFont(font)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    p.restore()
    return w
