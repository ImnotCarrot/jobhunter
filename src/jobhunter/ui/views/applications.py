"""Candidaturas: tablero Kanban (o tabla) por estado, con versiones de CV/carta y avisos."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidgetItem,
    QMenu,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from jobhunter.services.tracking import ApplicationRow
from jobhunter.ui.common import (
    BOARD_CHOICES,
    STATE_NAME,
    AppContext,
    error_box,
    fmt_dt,
    heading,
)
from jobhunter.ui.theme import STATE_TONE, score_tone
from jobhunter.ui.widgets.badge import Badge
from jobhunter.ui.widgets.card import Card
from jobhunter.ui.widgets.kanban import KanbanCard, KanbanList
from jobhunter.ui.widgets.pill_delegate import TONE_ROLE, PillDelegate
from jobhunter.ui.widgets.segmented import SegmentedControl

COLUMNS = ["Pts", "Oferta", "Empresa", "Estado", "CV", "Carta", "CV enviado", "Carta enviada",
           "Enviada el", "Última novedad", ""]  # fmt: skip
STALE_BRUSH = QBrush(QColor(255, 193, 7, 60))
COLUMN_WIDTH = 224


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
        if role == TONE_ROLE and col == 0:
            return score_tone(r.score)
        if role == TONE_ROLE and col == 3:
            return STATE_TONE.get(r.state, "neutral")
        if role == Qt.ItemDataRole.BackgroundRole and r.stale:
            return STALE_BRUSH
        if role == Qt.ItemDataRole.ToolTipRole and r.stale:
            return "Enviada sin novedades: conviene hacer seguimiento."
        return None


class ApplicationsView(QWidget):
    jobActivated = Signal(int)

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(heading("Candidaturas"))
        self.status = QLabel()
        self.status.setObjectName("muted")
        top.addWidget(self.status)
        top.addStretch(1)
        self.view_switch = SegmentedControl([("kanban", "Kanban"), ("table", "Tabla")])
        top.addWidget(self.view_switch)
        lay.addLayout(top)
        self.alert = QLabel()
        self.alert.setObjectName("alert")
        self.alert.setWordWrap(True)
        self.alert.setAccessibleName("Aviso de candidaturas sin novedades")
        lay.addWidget(self.alert)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_board())
        self.stack.addWidget(self._build_table())
        self.view_switch.changed.connect(
            lambda mode: self.stack.setCurrentIndex(int(mode == "table")))
        lay.addWidget(self.stack, 1)
        hint = QLabel("Arrastra una tarjeta o usa su selector para cambiar de estado. "
                      "Intro abre la ficha; el clic derecho muestra más acciones.")  # fmt: skip
        hint.setObjectName("muted")
        lay.addWidget(hint)
        ctx.bus.jobsChanged.connect(self.refresh)

    # ------------------------------------------------------------------ construcción
    def _build_table(self) -> QTableView:
        self.model = ApplicationsModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegate(PillDelegate(self.table))
        self.table.setAccessibleName("Candidaturas")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setShowGrid(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda *_: self._open_selected())
        self._context_menu_on(self.table)
        sc = QShortcut(QKeySequence("Return"), self.table)
        sc.setContext(Qt.ShortcutContext.WidgetShortcut)
        sc.activated.connect(self._open_selected)
        return self.table

    def _build_board(self) -> QScrollArea:
        self.columns: dict[str, KanbanList] = {}
        self.column_cards: dict[str, Card] = {}
        self.column_counts: dict[str, Badge] = {}
        board = QWidget()
        row = QHBoxLayout(board)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        for value, label in BOARD_CHOICES:
            card = Card(label, padding=8)
            card.setMinimumWidth(COLUMN_WIDTH)
            count = Badge("0")
            card.actions.addWidget(count)
            lst = KanbanList(value)
            lst.cardDropped.connect(self._move)
            lst.itemActivated.connect(
                lambda it: self.jobActivated.emit(it.data(Qt.ItemDataRole.UserRole)))
            self._context_menu_on(lst)
            card.body.addWidget(lst, 1)
            self.columns[value] = lst
            self.column_cards[value] = card
            self.column_counts[value] = count
            row.addWidget(card, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(board)
        scroll.setAccessibleName("Tablero Kanban")
        return scroll

    def _context_menu_on(self, widget: Any) -> None:
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        widget.customContextMenuRequested.connect(
            lambda pos, w=widget: self._show_menu(w, pos))

    def context_menu(self, job_id: int) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Abrir ficha", lambda: self.jobActivated.emit(job_id))
        moves = menu.addMenu("Mover a…")
        for value, label in BOARD_CHOICES:
            moves.addAction(label, lambda v=value: self._move(job_id, v))
        return menu

    def _show_menu(self, widget: Any, pos: QPoint) -> None:
        index = widget.indexAt(pos)
        if not index.isValid():
            return
        widget.setCurrentIndex(index)
        if widget is self.table:
            job_id = self.model.rows[index.row()].job_id
        else:
            job_id = index.data(Qt.ItemDataRole.UserRole)
        self.context_menu(job_id).exec(widget.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ datos
    def refresh(self) -> None:
        keep = self.selected_job()
        rows = self.ctx.backend.applications()
        self.model.set_rows(rows)
        self.status.setText(f"{len(rows)} candidatura(s)")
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
            it.setToolTip(f"#{r.job_id} {r.title} — {r.company}\n"
                          f"CV: {doc_label(r.cv)} · Carta: {doc_label(r.letter)}")  # fmt: skip
            lst = self.columns[r.state]
            lst.addItem(it)
            card = KanbanCard(r)
            card.stateChosen.connect(lambda state, jid=r.job_id: self._move(jid, state))
            lst.setItemWidget(it, card)
            if r.job_id == keep:
                lst.setCurrentItem(it)
        for state, lst in self.columns.items():
            self.column_counts[state].setText(str(lst.count()))
            lst.fit_cards()
        self.column_cards["new"].setVisible(self.columns["new"].count() > 0)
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
        if self.view_switch.mode() == "kanban":
            lists = sorted(self.columns.values(), key=lambda w: not w.hasFocus())
            for lst in lists:
                if lst.currentItem() is not None:
                    return lst.currentItem().data(Qt.ItemDataRole.UserRole)
            return None
        idx = self.table.currentIndex()
        return self.model.rows[idx.row()].job_id if idx.isValid() else None

    # ------------------------------------------------------------------ acciones
    def _open_selected(self, *_: Any) -> None:
        jid = self.selected_job()
        if jid is not None:
            self.jobActivated.emit(jid)

    def _move(self, job_id: int, state: str) -> None:
        try:
            self.ctx.backend.set_state(job_id, state)
        except Exception as exc:  # noqa: BLE001  TrackingError: p. ej. «lista» sin documentos
            error_box(self, "No se puede cambiar el estado", str(exc))
            self.refresh()
            return
        self.ctx.bus.message.emit(f"#{job_id}: {STATE_NAME[state]}", 3000)
        self.ctx.bus.jobsChanged.emit()
