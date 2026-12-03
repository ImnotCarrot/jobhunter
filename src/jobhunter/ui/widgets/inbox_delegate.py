"""Pintura de las filas de la Bandeja: puntuación, puesto en dos líneas y pills."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QModelIndex, QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from jobhunter.ui import theme
from jobhunter.ui.widgets.badge import paint_pill, pill_width

COL_SCORE, COL_TITLE, COL_REMOTE, COL_SENIORITY, COL_STATE = range(5)
ROW_HEIGHT = 48


class InboxDelegate(QStyledItemDelegate):
    """El modelo expone `rows`, `is_new(row)`, `subtitle(row)` y `pill(row, col)`."""

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        model: Any = index.model()
        row = model.rows[index.row()]
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, p, opt.widget)

        rect = option.rect.adjusted(8, 0, -8, 0)
        small = QFont(option.font)
        small.setPointSizeF(max(option.font.pointSizeF() - 1, 7.5))
        col = index.column()
        if col == COL_TITLE:
            self._paint_title(p, rect, option.font, small, model, row)
            return
        text, tone = model.pill(row, col)
        bold = QFont(small)
        bold.setBold(True)
        min_width = 38 if col == COL_SCORE else 0
        width = max(pill_width(bold, text), min_width)
        x = rect.center().x() - width / 2 if col == COL_SCORE else rect.left()
        paint_pill(p, x, rect.center().y() + 1, text, tone, bold, min_width)

    @staticmethod
    def _paint_title(p: QPainter, rect: QRect, font: QFont, small: QFont, model: Any,
                     row: Any) -> None:  # fmt: skip
        p.save()
        title_font = QFont(font)
        title_font.setBold(True)
        left = rect.left()
        if model.is_new(row):
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.PRIMARY))
            p.drawEllipse(left, rect.top() + 12, 7, 7)
            left += 13
        for text, f, color, y in ((row.title, title_font, theme.TEXT, rect.top() + 5),
                                  (model.subtitle(row), small, theme.MUTED, rect.top() + 25)):  # fmt: skip
            fm = QFontMetrics(f)
            width = rect.right() - left
            p.setFont(f)
            p.setPen(QColor(color))
            p.drawText(QRect(left, y, width, fm.height()), Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(text, Qt.TextElideMode.ElideRight, width))  # fmt: skip
            left = rect.left()
        p.restore()
