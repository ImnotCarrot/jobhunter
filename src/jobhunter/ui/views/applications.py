"""Candidaturas: tabla o tablero Kanban por estado, con versiones de CV/carta y avisos."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from jobhunter.services.tracking import ApplicationRow
from jobhunter.ui.common import (
    STATE_CHOICES,
    STATE_NAME,
    AppContext,
    error_box,
    fmt_dt,
    heading,
)

COLUMNS = ["Pts", "Oferta", "Empresa", "Estado", "CV", "Carta", "CV enviado", "Carta enviada",
           "Enviada el", "Última novedad", ""]  # fmt: skip
STALE_BRUSH = QBrush(QColor(255, 193, 7, 90))


def doc_label(d: Any) -> str:
    return d.label if d is not None else "—"


class ApplicationsModel(QAbstractTableModel):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.rows: list[ApplicationRow] = []

    def set_rows(self, rows: list[ApplicationRow]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008, N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008, N802
        return len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0) -> Any:  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return [
                "—" if r.score is None else f"{r.score:.0f}", r.title, r.company,
                STATE_NAME.get(r.state, r.state), doc_label(r.cv), doc_label(r.letter),
                doc_label(r.sent_cv), doc_label(r.sent_letter), fmt_dt(r.applied_at, False),
                fmt_dt(r.updated_at, False), "⚠ sin novedades" if r.stale else "",
            ][col]  # fmt: skip
        if role == Qt.ItemDataRole.BackgroundRole and r.stale:
            return STALE_BRUSH
        if role == Qt.ItemDataRole.ToolTipRole and r.stale:
            return "Enviada sin novedades: conviene hacer seguimiento."
        return None


class KanbanList(QListWidget):
    """Columna del tablero: acepta tarjetas arrastradas desde otras columnas."""

    cardDropped = Signal(int, str)  # job_id, estado destino

    def __init__(self, state: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setAccessibleName(f"Columna {STATE_NAME[state]}")
        self.setWordWrap(True)
        self.setMinimumWidth(190)

    def dropEvent(self, event: Any) -> None:  # noqa: N802
        src = event.source()
        if isinstance(src, KanbanList) and src is not self and src.currentItem() is not None:
            jid = src.currentItem().data(Qt.ItemDataRole.UserRole)
            event.setDropAction(Qt.DropAction.IgnoreAction)
            event.ignore()
            self.cardDropped.emit(jid, self.state)  # la vista recarga desde la BD
            return
        event.ignore()


class ApplicationsView(QWidget):
    jobActivated = Signal(int)

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(heading("Candidaturas"))
        top.addStretch(1)
        self.b_toggle = QPushButton("Ver como &Kanban")
        self.b_toggle.setCheckable(True)
        self.b_toggle.toggled.connect(self._toggle)
        top.addWidget(self.b_toggle)
        lay.addLayout(top)
        self.alert = QLabel()
        self.alert.setObjectName("alert")
        self.alert.setWordWrap(True)
        self.alert.setAccessibleName("Aviso de candidaturas sin novedades")
        lay.addWidget(self.alert)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        # tabla
        self.model = ApplicationsModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAccessibleName("Candidaturas")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setTabKeyNavigation(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setShowGrid(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda *_: self._open_selected())
        self.stack.addWidget(self.table)

        # kanban
        self.columns: dict[str, KanbanList] = {}
        board = QWidget()
        bl = QHBoxLayout(board)
        for value, label in STATE_CHOICES:
            col = QVBoxLayout()
            title = QLabel(label)
            title.setObjectName("h2")
            col.addWidget(title)
            lst = KanbanList(value)
            lst.cardDropped.connect(self._move)
            lst.itemActivated.connect(lambda it: self.jobActivated.emit(it.data(Qt.ItemDataRole.UserRole)))
            self.columns[value] = lst
            col.addWidget(lst, 1)
            bl.addLayout(col)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(board)
        scroll.setAccessibleName("Tablero Kanban")
        self.stack.addWidget(scroll)

        # mover con teclado (alternativa al arrastre)
        row = QHBoxLayout()
        self.b_open = QPushButton("&Abrir ficha")
        self.b_open.clicked.connect(self._open_selected)
        self.move_to = QComboBox()
        self.move_to.setAccessibleName("Nuevo estado")
        for value, label in STATE_CHOICES:
            self.move_to.addItem(label, value)
        self.b_move = QPushButton("&Mover a este estado")
        self.b_move.clicked.connect(self._move_selected)
        row.addWidget(self.b_open)
        row.addStretch(1)
        row.addWidget(QLabel("Cambiar estado:"))
        row.addWidget(self.move_to)
        row.addWidget(self.b_move)
        lay.addLayout(row)
        sc = QShortcut(QKeySequence("Return"), self.table)
        sc.setContext(Qt.ShortcutContext.WidgetShortcut)
        sc.activated.connect(self._open_selected)

        ctx.bus.jobsChanged.connect(self.refresh)

    # ------------------------------------------------------------------ datos
    def refresh(self) -> None:
        keep = self.selected_job()
        rows = self.ctx.backend.applications()
        self.model.set_rows(rows)
        for lst in self.columns.values():
            lst.clear()
        for r in rows:
            text = f"#{r.job_id} {r.title}\n{r.company}"
            if r.state == "applied" and r.sent_cv is not None:
                text += f"\nCV {r.sent_cv.label}"
            if r.stale:
                text += "\n⚠ sin novedades"
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, r.job_id)
            if r.stale:
                it.setBackground(STALE_BRUSH)
            it.setToolTip(f"{r.title} — {r.company}\nCV: {doc_label(r.cv)} · Carta: {doc_label(r.letter)}")
            self.columns[r.state].addItem(it)
        stale = [r for r in rows if r.stale]
        days = self.ctx.backend.stale_days
        self.alert.setVisible(bool(stale))
        self.alert.setText(
            f"⚠ {len(stale)} candidatura(s) enviada(s) sin novedades desde hace más de {days} días: "
            + ", ".join(f"#{r.job_id} {r.company}" for r in stale[:5])
            + ("…" if len(stale) > 5 else ""))  # fmt: skip
        if keep is not None:
            for i, r in enumerate(rows):
                if r.job_id == keep:
                    self.table.selectRow(i)

    def selected_job(self) -> int | None:
        if self.stack.currentIndex() == 1:
            for lst in self.columns.values():
                if lst.currentItem() is not None and lst.hasFocus():
                    return lst.currentItem().data(Qt.ItemDataRole.UserRole)
            for lst in self.columns.values():
                if lst.currentItem() is not None:
                    return lst.currentItem().data(Qt.ItemDataRole.UserRole)
            return None
        idx = self.table.currentIndex()
        return self.model.rows[idx.row()].job_id if idx.isValid() else None

    # ------------------------------------------------------------------ acciones
    def _toggle(self, on: bool) -> None:
        self.stack.setCurrentIndex(1 if on else 0)
        self.b_toggle.setText("Ver como &tabla" if on else "Ver como &Kanban")

    def _open_selected(self, *_: Any) -> None:
        jid = self.selected_job()
        if jid is not None:
            self.jobActivated.emit(jid)

    def _move_selected(self) -> None:
        jid = self.selected_job()
        if jid is not None:
            self._move(jid, self.move_to.currentData())

    def _move(self, job_id: int, state: str) -> None:
        try:
            self.ctx.backend.set_state(job_id, state)
        except Exception as exc:  # noqa: BLE001  TrackingError: p. ej. «lista» sin documentos
            error_box(self, "No se puede cambiar el estado", str(exc))
            self.refresh()
            return
        self.ctx.bus.message.emit(f"#{job_id}: {STATE_NAME[state]}", 3000)
        self.ctx.bus.jobsChanged.emit()
