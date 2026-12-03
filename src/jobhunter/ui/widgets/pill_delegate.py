"""Delegate genérico: pinta como pill las celdas cuyo modelo expone un tono en `TONE_ROLE`."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from jobhunter.ui.widgets.badge import paint_pill, pill_width

TONE_ROLE = Qt.ItemDataRole.UserRole + 5


class PillDelegate(QStyledItemDelegate):
    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        tone = index.data(TONE_ROLE)
        if not tone:
            super().paint(p, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, p, opt.widget)
        paint_pill(p, option.rect.left() + 6, option.rect.center().y() + 1, text, tone, option.font)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # noqa: N802
        size = super().sizeHint(option, index)
        if index.data(TONE_ROLE):
            text = str(index.data(Qt.ItemDataRole.DisplayRole))
            size.setWidth(pill_width(option.font, text) + 16)
        return size
