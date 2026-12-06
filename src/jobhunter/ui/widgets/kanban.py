"""Tablero Kanban: columnas que aceptan arrastre y tarjetas de candidatura."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QModelIndex, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QDrag, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from jobhunter.services.tracking import ApplicationRow
from jobhunter.ui.common import BOARD_CHOICES, STATE_NAME
from jobhunter.ui.theme import score_tone
from jobhunter.ui.widgets.badge import Badge


class _BackgroundDelegate(QStyledItemDelegate):
    """Solo el fondo: el contenido lo pone la tarjeta (el texto del item queda para accesibilidad)."""

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, p, opt.widget)


class _StateCombo(QComboBox):
    def wheelEvent(self, event: Any) -> None:  # noqa: N802
        event.ignore()  # la rueda desplaza la columna; no cambia el estado sin querer


class KanbanCard(QWidget):
    stateChosen = Signal(str)

    def __init__(self, row: ApplicationRow, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)
        title = QLabel(row.title)
        title.setObjectName("h2")
        title.setWordWrap(True)
        company = QLabel(row.company)
        company.setObjectName("muted")
        company.setWordWrap(True)
        lay.addWidget(title)
        lay.addWidget(company)
        meta = QHBoxLayout()
        score = "—" if row.score is None else f"{row.score:.0f}"
        meta.addWidget(Badge(score, score_tone(row.score)))
        docs = QLabel(versions(row))
        docs.setObjectName("muted")
        meta.addWidget(docs, 1)
        lay.addLayout(meta)
        if row.stale:
            lay.addWidget(Badge("⚠ sin novedades", "warning"))
        self.combo = _StateCombo()
        self.combo.setAccessibleName(f"Estado de {row.title}")
        for value, label in BOARD_CHOICES:
            self.combo.addItem(label, value)
        self.combo.setCurrentIndex(self.combo.findData(row.state))
        # diferido: mover la tarjeta destruye este combo
        self.combo.activated.connect(self._chosen)
        lay.addWidget(self.combo)

    def _chosen(self, _index: int) -> None:
        state = self.combo.currentData()
        QTimer.singleShot(0, self, lambda: self.stateChosen.emit(state))


def versions(row: ApplicationRow) -> str:
    """Versiones adjuntas; en las enviadas, las que se enviaron."""
    cv, letter = row.sent_cv or row.cv, row.sent_letter or row.letter
    parts = [f"{name} v{d.version}" for name, d in (("CV", cv), ("Carta", letter)) if d]
    return " · ".join(parts) or "Sin documentos"


class KanbanList(QListWidget):
    """Columna del tablero: acepta tarjetas arrastradas desde otras columnas."""

    cardDropped = Signal(int, str)  # job_id, estado destino

    def __init__(self, state: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.setObjectName("kanban")
        self.setItemDelegate(_BackgroundDelegate(self))
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setAccessibleName(f"Columna {STATE_NAME[state]}")

    def fit_cards(self) -> None:
        """Ajusta la altura de cada item al ancho actual (los títulos saltan de línea)."""
        width = self.viewport().width() - 8
        for i in range(self.count()):
            item = self.item(i)
            card = self.itemWidget(item)
            if card is None:
                continue
            height = card.heightForWidth(width) if card.hasHeightForWidth() else -1
            hint = card.sizeHint()
            hint.setWidth(width)
            hint.setHeight(max(height, hint.height()) + 4)
            item.setSizeHint(hint)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit_cards()

    def startDrag(self, actions: Qt.DropAction) -> None:  # noqa: N802
        item = self.currentItem()
        card = self.itemWidget(item) if item is not None else None
        if card is None:
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData([item]))
        drag.setPixmap(card.grab())
        drag.setHotSpot(QPoint(card.width() // 2, 16))
        drag.exec(Qt.DropAction.MoveAction)

    def dropEvent(self, event: Any) -> None:  # noqa: N802
        src = event.source()
        if isinstance(src, KanbanList) and src is not self and src.currentItem() is not None:
            jid = src.currentItem().data(Qt.ItemDataRole.UserRole)
            event.setDropAction(Qt.DropAction.IgnoreAction)
            event.ignore()
            self.cardDropped.emit(jid, self.state)  # la vista recarga desde la BD
            return
        event.ignore()
