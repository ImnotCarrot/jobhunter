"""Bandeja: ofertas ordenadas por puntuación, filtros combinables y acciones rápidas."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from jobhunter.db.base import utcnow
from jobhunter.services.tracking import InboxFilters, InboxRow
from jobhunter.ui.common import (
    FEEDBACK_NAME,
    REMOTE_NAME,
    SENIORITY_NAME,
    STATE_CHOICES,
    STATE_NAME,
    AppContext,
    debounce,
    fmt_dt,
    heading,
)

MAX_AGE_DAYS = 14  # dos semanas
COLUMNS = ["Pts", "Título", "Empresa", "Fuente", "Ubicación", "Modalidad", "Seniority", "Estado",
           "Valoración", "Vista"]  # fmt: skip
DATE_CHOICES: list[tuple[str, Any]] = [
    ("Cualquier fecha", None), ("Desde la última sesión", "session"), ("Últimas 24 h", 1),
    ("Últimos 7 días", 7), ("Últimos 30 días", 30),
]  # fmt: skip


class InboxModel(QAbstractTableModel):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.rows: list[InboxRow] = []
        self.new_since: datetime | None = None

    def set_rows(self, rows: list[InboxRow], new_since: datetime | None) -> None:
        self.beginResetModel()
        self.rows, self.new_since = rows, new_since
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008, N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008, N802
        return len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0) -> Any:  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def is_new(self, r: InboxRow) -> bool:
        return bool(self.new_since and r.first_seen_at and r.first_seen_at >= self.new_since)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return [
                "—" if r.score is None else f"{r.score:.0f}", r.title, r.company, r.source,
                r.location, REMOTE_NAME.get(r.remote_type, r.remote_type),
                SENIORITY_NAME.get(r.seniority, r.seniority), STATE_NAME.get(r.state, r.state),
                FEEDBACK_NAME.get(r.feedback, ""), fmt_dt(r.first_seen_at, with_time=False),
            ][col]  # fmt: skip
        if role == Qt.ItemDataRole.FontRole and self.is_new(r):
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.ItemDataRole.TextAlignmentRole and col == 0:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"#{r.job_id} {r.title} — {r.company}" + (" · nueva" if self.is_new(r) else "")
        if role == Qt.ItemDataRole.UserRole:
            return r.job_id
        return None


class InboxView(QWidget):
    jobActivated = Signal(int)
    searchRequested = Signal()

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(heading("Bandeja"))
        top.addStretch(1)
        self.counter = QPushButton()
        self.counter.setObjectName("badge")
        self.counter.setAccessibleName("Ofertas nuevas desde la última sesión")
        self.counter.setAccessibleDescription("Pulsa para ver solo las ofertas nuevas")
        self.counter.clicked.connect(self.show_new_only)
        self.first_session = QLabel("Primera sesión: aquí verás lo nuevo la próxima vez")
        self.first_session.setObjectName("muted")
        top.addWidget(self.first_session)
        top.addWidget(self.counter)
        self.b_search = QPushButton("Buscar nuevas &ofertas")
        self.b_search.setToolTip("Recolecta las ofertas nuevas de todas las fuentes (sin repetidas)")
        self.b_search.clicked.connect(self.searchRequested.emit)
        top.addWidget(self.b_search)
        lay.addLayout(top)

        # filtros
        fl = QHBoxLayout()
        self.f_source = self._combo("Fuente", [("Todas las fuentes", None)])
        self.f_seniority = self._combo("Seniority", [("Toda seniority", None)] + [
            (v, k) for k, v in SENIORITY_NAME.items()])  # fmt: skip
        self.f_remote = self._combo("Modalidad", [("Toda modalidad", None)] + [
            (v, k) for k, v in REMOTE_NAME.items()])  # fmt: skip
        self.f_date = self._combo("Fecha", DATE_CHOICES)
        self.f_state = self._combo("Estado", [("Activas (sin descartadas)", None)] + [
            (label, value) for value, label in STATE_CHOICES])  # fmt: skip
        self.f_company = QLineEdit()
        self.f_company.setPlaceholderText("Empresa…")
        self.f_company.setAccessibleName("Filtrar por empresa")
        self.f_company.setClearButtonEnabled(True)
        for w in (self.f_source, self.f_seniority, self.f_remote, self.f_date, self.f_state,
                  self.f_company):  # fmt: skip
            fl.addWidget(w)
        self.f_recent = QCheckBox(f"Ocultar publicadas hace más de {MAX_AGE_DAYS} días")
        self.f_recent.setChecked(True)
        self.f_recent.setAccessibleName("Ocultar ofertas antiguas")
        self.f_recent.setToolTip("Las ofertas sin fecha de publicación se muestran siempre")
        fl.addWidget(self.f_recent)
        lay.addLayout(fl)

        self.model = InboxModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAccessibleName("Ofertas")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setShowGrid(False)
        self.table.setTabKeyNavigation(False)  # Tab sale de la tabla (flechas para moverse)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)  # ubicación: larga y poco útil
        h.resizeSection(4, 150)
        self.table.doubleClicked.connect(self._activate)
        lay.addWidget(self.table, 1)

        # acciones rápidas
        al = QHBoxLayout()
        self.b_open = self._button("&Abrir ficha (Intro)", self._activate)
        self.b_interest = self._button("Me &interesa (I)", lambda: self._state("interesting"))
        self.b_discard = self._button("&Descartar (D)", lambda: self._state("discarded"))
        self.b_like = self._button("&Like (L)", lambda: self._rate("like"))
        self.b_dislike = self._button("Dislike (&K)", lambda: self._rate("dislike"))
        for b in (self.b_open, self.b_interest, self.b_discard, self.b_like, self.b_dislike):
            al.addWidget(b)
        al.addStretch(1)
        self.status = QLabel()
        al.addWidget(self.status)
        lay.addLayout(al)

        for key, fn in (("Return", self._activate), ("Enter", self._activate),
                        ("I", lambda: self._state("interesting")),
                        ("D", lambda: self._state("discarded")),
                        ("L", lambda: self._rate("like")), ("K", lambda: self._rate("dislike"))):  # fmt: skip
            sc = QShortcut(QKeySequence(key), self.table)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(fn)

        self._refilter = debounce(self, 250, self.refresh)
        for c in (self.f_source, self.f_seniority, self.f_remote, self.f_date, self.f_state):
            c.currentIndexChanged.connect(self.refresh)
        self.f_recent.toggled.connect(self.refresh)
        self.f_company.textChanged.connect(self._refilter.start)
        ctx.bus.jobsChanged.connect(self.reload)

    # ------------------------------------------------------------------ helpers
    def _combo(self, name: str, items: list[tuple[str, Any]]) -> QComboBox:
        c = QComboBox()
        c.setAccessibleName(name)
        for label, value in items:
            c.addItem(label, value)
        return c

    def _button(self, text: str, fn: Any) -> QPushButton:
        b = QPushButton(text)
        b.clicked.connect(fn)
        return b

    def filters(self) -> InboxFilters:
        since = None
        d = self.f_date.currentData()
        if d == "session":
            since = self.ctx.last_session
        elif isinstance(d, int):
            since = utcnow() - timedelta(days=d)
        val = lambda c: [c.currentData()] if c.currentData() else None  # noqa: E731
        return InboxFilters(
            sources=val(self.f_source), seniority=val(self.f_seniority),
            remote=val(self.f_remote), since=since, company=self.f_company.text(),
            states=val(self.f_state),
            max_age_days=MAX_AGE_DAYS if self.f_recent.isChecked() else None,
        )  # fmt: skip

    def show_new_only(self) -> None:
        """El contador filtra la tabla por «desde la última sesión» (pulsar de nuevo la quita)."""
        i = self.f_date.findData("session")
        self.f_date.setCurrentIndex(0 if self.f_date.currentIndex() == i else i)

    def selected_job(self) -> int | None:
        idx = self.table.currentIndex()
        if not idx.isValid():
            return None
        return self.model.rows[idx.row()].job_id

    # ------------------------------------------------------------------ datos
    def reload(self) -> None:
        """Recarga fuentes disponibles + contador + tabla."""
        cur = self.f_source.currentData()
        self.f_source.blockSignals(True)
        self.f_source.clear()
        self.f_source.addItem("Todas las fuentes", None)
        for s in self.ctx.backend.sources():
            self.f_source.addItem(s, s)
        i = self.f_source.findData(cur)
        self.f_source.setCurrentIndex(max(i, 0))
        self.f_source.blockSignals(False)
        since = self.ctx.last_session
        n = self.ctx.backend.count_new_since(since)
        self.first_session.setVisible(since is None)
        self.counter.setVisible(since is not None)
        self.counter.setText(f"{n} nueva(s) desde tu última sesión")
        self.counter.setEnabled(n > 0)
        self.counter.setToolTip("Mostrar solo las nuevas" if n else "No hay ofertas nuevas")
        self.refresh()

    def refresh(self) -> None:
        keep = self.selected_job()
        rows = self.ctx.backend.inbox(self.filters())
        self.model.set_rows(rows, self.ctx.last_session)
        self.status.setText(f"{len(rows)} oferta(s)")
        if rows:
            ids = [r.job_id for r in rows]
            row = ids.index(keep) if keep in ids else 0
            self.table.selectRow(row)

    # ------------------------------------------------------------------ acciones
    def _activate(self, *_: Any) -> None:
        jid = self.selected_job()
        if jid is not None:
            self.jobActivated.emit(jid)

    def _state(self, state: str) -> None:
        jid = self.selected_job()
        if jid is None:
            return
        self.ctx.backend.set_state(jid, state)
        self.ctx.bus.message.emit(f"#{jid}: {STATE_NAME[state]}", 3000)
        self.ctx.bus.jobsChanged.emit()

    def _rate(self, value: str) -> None:
        jid = self.selected_job()
        if jid is None:
            return
        self.ctx.backend.rate(jid, value)
        self.ctx.bus.message.emit(f"#{jid}: {value}", 3000)
        self.ctx.bus.jobsChanged.emit()
