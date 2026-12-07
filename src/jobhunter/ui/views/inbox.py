"""Bandeja: triaje maestro-detalle con ofertas por puntuación, filtros y vista rápida."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from jobhunter.db.base import utcnow
from jobhunter.services.tracking import InboxFilters, InboxRow
from jobhunter.ui import theme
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
    open_url,
)
from jobhunter.ui.widgets.badge import repolish
from jobhunter.ui.widgets.card import Card
from jobhunter.ui.widgets.inbox_delegate import (
    COL_REMOTE,
    COL_SCORE,
    COL_SENIORITY,
    COL_STATE,
    COL_TITLE,
    ROW_HEIGHT,
    InboxDelegate,
)
from jobhunter.ui.widgets.quick_view import QuickView

MAX_AGE_DAYS = 14  # dos semanas
COLUMNS = ["Pts", "Puesto", "Modalidad", "Experiencia", "Estado"]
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

    def subtitle(self, r: InboxRow) -> str:
        parts = [r.company, r.location, r.source, f"vista {fmt_dt(r.first_seen_at, False)}",
                 FEEDBACK_NAME.get(r.feedback, "")]  # fmt: skip
        return "  ·  ".join(p for p in parts if p)

    def pill(self, r: InboxRow, col: int) -> tuple[str, str]:
        """Texto y tono del pill de una columna."""
        if col == COL_SCORE:
            return ("—" if r.score is None else f"{r.score:.0f}"), theme.score_tone(r.score)
        if col == COL_REMOTE:
            text = "—" if r.remote_type == "unknown" else REMOTE_NAME.get(r.remote_type, "—")
            return text, theme.REMOTE_TONE.get(r.remote_type, "neutral")
        if col == COL_SENIORITY:
            text = SENIORITY_NAME.get(r.seniority, "—")
            return text, theme.SENIORITY_TONE.get(r.seniority, "neutral")
        if r.feedback and r.state in ("new", "viewed"):  # like/dislike pesa más que «Vista»
            return ("Like" if r.feedback == "like" else "Dislike"), (
                "success" if r.feedback == "like" else "danger"
            )
        return STATE_NAME.get(r.state, r.state), theme.STATE_TONE.get(r.state, "neutral")

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        col = index.column()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            if col == COL_TITLE:
                return f"{r.title} — {self.subtitle(r)}"
            return self.pill(r, col)[0]
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_SCORE:
                return r.summary or "Sin puntuación todavía"
            return f"#{r.job_id} {r.title} — {r.company}" + (" · nueva" if self.is_new(r) else "")
        if role == Qt.ItemDataRole.UserRole:
            return r.job_id
        return None


class InboxView(QWidget):
    jobActivated = Signal(int)
    prepareRequested = Signal(int)
    pasteRequested = Signal()
    searchRequested = Signal()
    pendingRequested = Signal()

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(heading("Bandeja"))
        self.status = QLabel()
        self.status.setObjectName("muted")
        top.addWidget(self.status)
        top.addStretch(1)
        self.counter = QPushButton()
        self.counter.setObjectName("chip")
        self.counter.setAccessibleName("Ofertas nuevas desde la última sesión")
        self.counter.setAccessibleDescription("Pulsa para ver solo las ofertas nuevas")
        self.counter.clicked.connect(self.show_new_only)
        self.first_session = QLabel("Primera sesión: aquí verás lo nuevo la próxima vez")
        self.first_session.setObjectName("muted")
        top.addWidget(self.first_session)
        top.addWidget(self.counter)
        self.b_paste = QPushButton("Pegar oferta…")
        self.b_paste.clicked.connect(self.pasteRequested.emit)
        top.addWidget(self.b_paste)
        self.b_pending = QPushButton("Analizar pendientes")
        self.b_pending.setToolTip("Importa las alertas del correo, analiza con el LLM todas las "
                                  "ofertas que faltan y vuelve a puntuar")  # fmt: skip
        self.b_pending.clicked.connect(self.pendingRequested.emit)
        top.addWidget(self.b_pending)
        self.b_search = QPushButton("Buscar nuevas ofertas")
        self.b_search.setObjectName("primary")
        self.b_search.setToolTip("Recolecta las ofertas nuevas de todas las fuentes (sin repetidas)")
        self.b_search.clicked.connect(self.searchRequested.emit)
        top.addWidget(self.b_search)
        lay.addLayout(top)
        lay.addWidget(self._build_filters())

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_table())
        self.quick = QuickView()
        split.addWidget(self.quick)
        split.setStretchFactor(0, 62)
        split.setStretchFactor(1, 38)
        split.setSizes([620, 380])
        lay.addWidget(split, 1)

        self.b_open, self.b_interest = self.quick.b_open, self.quick.b_interest
        self.b_discard = self.quick.b_discard
        self.b_like, self.b_dislike = self.quick.b_like, self.quick.b_dislike
        self.b_open.clicked.connect(self._activate)
        self.b_interest.clicked.connect(lambda: self._state("interesting"))
        self.b_discard.clicked.connect(lambda: self._state("discarded"))
        self.b_like.clicked.connect(lambda: self._rate("like"))
        self.b_dislike.clicked.connect(lambda: self._rate("dislike"))
        self.quick.b_prepare.clicked.connect(self._prepare)
        self.quick.link.linkActivated.connect(open_url)

        for key, fn in (("Return", self._activate), ("Enter", self._activate),
                        ("I", lambda: self._state("interesting")),
                        ("D", lambda: self._state("discarded")),
                        ("L", lambda: self._rate("like")), ("K", lambda: self._rate("dislike"))):  # fmt: skip
            sc = QShortcut(QKeySequence(key), self.table)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(fn)

        self._refilter = debounce(self, 250, self.refresh)
        for c in self._combos:
            c.currentIndexChanged.connect(self.refresh)
        self.f_recent.toggled.connect(self.refresh)
        self.f_company.textChanged.connect(self._refilter.start)
        ctx.bus.jobsChanged.connect(self.reload)

    # ------------------------------------------------------------------ construcción
    def _build_filters(self) -> Card:
        card = Card(padding=10)
        fl = QHBoxLayout()
        fl.setSpacing(8)
        self.f_source = self._combo("Fuente", [("Todas las fuentes", None)])
        self.f_seniority = self._combo("Experiencia", [("Toda experiencia", None)] + [
            (v, k) for k, v in SENIORITY_NAME.items()])  # fmt: skip
        self.f_remote = self._combo("Modalidad", [("Toda modalidad", None)] + [
            (v, k) for k, v in REMOTE_NAME.items()])  # fmt: skip
        self.f_date = self._combo("Fecha", DATE_CHOICES)
        self.f_state = self._combo("Estado", [("Sin descartadas", None)] + [
            (label, value) for value, label in STATE_CHOICES])  # fmt: skip
        self._combos = (self.f_source, self.f_seniority, self.f_remote, self.f_date, self.f_state)
        self.f_company = QLineEdit()
        self.f_company.setPlaceholderText("Empresa…")
        self.f_company.setAccessibleName("Filtrar por empresa")
        self.f_company.setClearButtonEnabled(True)
        for w in (*self._combos, self.f_company):
            fl.addWidget(w, 1)
        card.body.addLayout(fl)
        second = QHBoxLayout()
        self.f_recent = QCheckBox(f"Ocultar publicadas hace más de {MAX_AGE_DAYS} días")
        self.f_recent.setChecked(True)
        self.f_recent.setAccessibleName("Ocultar ofertas antiguas")
        self.f_recent.setToolTip("Las ofertas sin fecha de publicación se muestran siempre")
        second.addWidget(self.f_recent)
        second.addStretch(1)
        self.b_clear = QPushButton("Limpiar filtros")
        self.b_clear.setObjectName("ghost")
        self.b_clear.clicked.connect(self.clear_filters)
        second.addWidget(self.b_clear)
        card.body.addLayout(second)
        return card

    def _build_table(self) -> QTableView:
        self.model = InboxModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegate(InboxDelegate(self.table))
        self.table.setAccessibleName("Ofertas")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.table.setShowGrid(False)
        self.table.setTabKeyNavigation(False)  # Tab sale de la tabla (flechas para moverse)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        h.setSectionResizeMode(COL_TITLE, QHeaderView.ResizeMode.Stretch)
        h.setMinimumSectionSize(40)
        for col, width in ((COL_SCORE, 62), (COL_REMOTE, 100), (COL_SENIORITY, 122),
                           (COL_STATE, 104)):  # fmt: skip
            h.resizeSection(col, width)
        self.table.doubleClicked.connect(self._activate)
        self.table.selectionModel().currentRowChanged.connect(lambda *_: self._update_quick())
        return self.table

    # ------------------------------------------------------------------ helpers
    def _combo(self, name: str, items: list[tuple[str, Any]]) -> QComboBox:
        c = QComboBox()
        c.setAccessibleName(name)
        c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(8)
        for label, value in items:
            c.addItem(label, value)
        return c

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

    def clear_filters(self) -> None:
        widgets = (*self._combos, self.f_company, self.f_recent)
        for w in widgets:
            w.blockSignals(True)
        for c in self._combos:
            c.setCurrentIndex(0)
        self.f_company.clear()
        self.f_recent.setChecked(True)
        for w in widgets:
            w.blockSignals(False)
        self._refilter.stop()
        self.refresh()

    def _mark_active_filters(self) -> None:
        changed = not self.f_recent.isChecked()
        for w in (*self._combos, self.f_company):
            on = w.currentIndex() > 0 if isinstance(w, QComboBox) else bool(w.text().strip())
            changed = changed or on
            if bool(w.property("active")) != on:
                w.setProperty("active", on)
                repolish(w)
        self.b_clear.setEnabled(changed)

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
        previous = max(self.table.currentIndex().row(), 0)
        rows = self.ctx.backend.inbox(self.filters())
        self.model.set_rows(rows, self.ctx.last_session)
        self.status.setText(f"{len(rows)} oferta(s)")
        if rows:
            ids = [r.job_id for r in rows]
            # si la seleccionada desaparece (descartada), se queda en la misma posición
            self.table.selectRow(ids.index(keep) if keep in ids else min(previous, len(rows) - 1))
        self._mark_active_filters()
        self._update_quick()

    def _update_quick(self) -> None:
        jid = self.selected_job()
        if jid is None:
            self.quick.clear()
        else:
            self.quick.show_job(self.ctx.backend.job_detail(jid))

    # ------------------------------------------------------------------ acciones
    def _activate(self, *_: Any) -> None:
        jid = self.selected_job()
        if jid is not None:
            self.jobActivated.emit(jid)

    def _prepare(self) -> None:
        jid = self.selected_job()
        if jid is not None:
            self.prepareRequested.emit(jid)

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
