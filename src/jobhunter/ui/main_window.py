"""Ventana principal: navegación lateral, páginas, barra de progreso y panel de tareas."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from jobhunter.db.base import utcnow
from jobhunter.ui.common import AppContext
from jobhunter.ui.views.applications import ApplicationsView
from jobhunter.ui.views.documents import DocumentsView
from jobhunter.ui.views.inbox import InboxView
from jobhunter.ui.views.job_detail import JobDetailView
from jobhunter.ui.views.settings import SettingsView
from jobhunter.ui.views.sources import SourcesView
from jobhunter.ui.worker import STATE_LABELS, TaskState

PAGES = ["Bandeja", "Oferta", "Documentos", "Candidaturas", "Fuentes", "Ajustes"]
SESSION_KEY = "last_session_at"


class TaskPanel(QWidget):
    """Cola de tareas del worker: estado, mensaje de progreso y cancelación de pendientes."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.setAccessibleName("Tareas en segundo plano")
        lay.addWidget(self.list)
        self.b_cancel = QPushButton("&Cancelar la tarea en cola")
        self.b_cancel.clicked.connect(self.cancel_selected)
        lay.addWidget(self.b_cancel)
        ctx.runner.queueChanged.connect(self.refresh)
        ctx.runner.taskProgress.connect(lambda *_: self.refresh())

    def refresh(self) -> None:
        self.list.clear()
        for t in reversed(self.ctx.runner.tasks()):
            text = f"[{STATE_LABELS[t.state]}] {t.name}"
            if t.message:
                text += f" — {t.message}"
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, t.id)
            it.setToolTip(text)
            self.list.addItem(it)

    def cancel_selected(self) -> None:
        it = self.list.currentItem()
        if it is not None:
            self.ctx.runner.cancel(it.data(Qt.ItemDataRole.UserRole))


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle("JobHunter")
        self.resize(1280, 800)

        central = QWidget()
        row = QHBoxLayout(central)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.nav.setAccessibleName("Navegación")
        for i, name in enumerate(PAGES, 1):
            it = QListWidgetItem(name)
            it.setToolTip(f"Ctrl+{i}")
            self.nav.addItem(it)
        self.stack = QStackedWidget()
        panel = QWidget()
        panel.setObjectName("navPanel")
        panel.setFixedWidth(210)
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 8)
        pl.setSpacing(0)
        app_title = QLabel("JobHunter")
        app_title.setObjectName("appTitle")
        pl.addWidget(app_title)
        pl.addWidget(self.nav, 1)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(panel)
        row.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.inbox = InboxView(ctx)
        self.detail = JobDetailView(ctx)
        self.documents = DocumentsView(ctx)
        self.applications = ApplicationsView(ctx)
        self.sources = SourcesView(ctx)
        self.settings = SettingsView(ctx)
        for page in (self.inbox, self.detail, self.documents, self.applications, self.sources,
                     self.settings):  # fmt: skip
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self._go)

        # tareas
        self.dock = QDockWidget("Tareas en segundo plano", self)
        self.dock.setWidget(TaskPanel(ctx))
        self.dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.dock)
        self.dock.hide()

        sb = self.statusBar()
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setMaximumWidth(160)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)  # solo se muestra mientras hay tareas
        self.progress.setAccessibleName("Progreso de las tareas")
        self.task_label = QLabel("Sin tareas")
        self.task_label.setAccessibleName("Tarea actual")
        self.b_tasks = QPushButton("&Tareas")
        self.b_tasks.setCheckable(True)
        self.b_tasks.toggled.connect(self.dock.setVisible)
        self.dock.visibilityChanged.connect(self.b_tasks.setChecked)
        sb.addPermanentWidget(self.task_label)
        sb.addPermanentWidget(self.progress)
        sb.addPermanentWidget(self.b_tasks)

        # señales
        bus = ctx.bus
        bus.message.connect(lambda text, ms: self.statusBar().showMessage(text, ms))
        bus.openJob.connect(self.show_job)
        bus.openDocuments.connect(self.show_documents)
        self.inbox.jobActivated.connect(bus.openJob.emit)
        self.inbox.searchRequested.connect(self.sources.search_now)
        self.applications.jobActivated.connect(bus.openJob.emit)
        self.detail.openDocuments.connect(bus.openDocuments.emit)
        runner = ctx.runner
        runner.queueChanged.connect(self._update_progress)
        runner.taskProgress.connect(lambda info, msg: self.task_label.setText(f"{info.name}: {msg}"))

        for i in range(len(PAGES)):
            sc = QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self)
            sc.activated.connect(lambda i=i: self.nav.setCurrentRow(i))
        QShortcut(QKeySequence("F5"), self).activated.connect(self.refresh_all)
        QShortcut(QKeySequence("Ctrl+T"), self).activated.connect(self.b_tasks.toggle)

        self.nav.setCurrentRow(0)
        self.refresh_all()
        self.inbox.table.setFocus()

    # ------------------------------------------------------------------ navegación
    def _go(self, row: int) -> None:
        if row < 0:
            return
        self.stack.setCurrentIndex(row)
        page = self.stack.currentWidget()
        if page is self.applications:
            self.applications.refresh()
        elif page is self.sources:
            self.sources.refresh()

    def show_job(self, job_id: int) -> None:
        self.detail.load(job_id)
        self.nav.setCurrentRow(1)

    def show_documents(self, job_id: int) -> None:
        self.documents.load(job_id)
        self.nav.setCurrentRow(2)

    def search_on_start(self) -> None:
        """Búsqueda automática al abrir la app (si `collection.search_on_start`)."""
        if self.ctx.backend.app_cfg.collection.search_on_start:
            self.sources.search_now(auto=True)

    def refresh_all(self) -> None:
        self.inbox.reload()
        self.applications.refresh()
        self.sources.refresh()

    # ------------------------------------------------------------------ progreso
    def _update_progress(self) -> None:
        active = self.ctx.runner.active()
        self.progress.setVisible(bool(active))
        if not active:
            self.progress.setRange(0, 1)
            self.progress.setValue(1)
            self.task_label.setText("Sin tareas")
            self.b_tasks.setText("&Tareas")
            return
        self.progress.setRange(0, 0)  # indeterminada: hay trabajo en marcha
        running = next((t for t in active if t.state == TaskState.RUNNING), active[0])
        self.task_label.setText(f"{running.name}: {running.message or 'trabajando…'}")
        self.b_tasks.setText(f"&Tareas ({len(active)})")

    # ------------------------------------------------------------------ cierre
    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        runner = self.ctx.runner
        if runner.busy:
            r = QMessageBox.question(
                self, "Procesos en segundo plano",
                "Hay procesos en segundo plano. ¿Estás seguro de que quieres cerrar?",
            )  # fmt: skip
            if r != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            # Se cancelan las pendientes; la que está en marcha no se puede interrumpir y NO se
            # espera (bloquearía la interfaz minutos). El proceso termina en `main` (los
            # pasos del pipeline son idempotentes y reanudables).
            for t in runner.active():
                runner.cancel(t.id)
        self.detail.save_notes()
        self.ctx.settings.setValue(SESSION_KEY, utcnow().isoformat())
        self.ctx.settings.sync()
        event.accept()

