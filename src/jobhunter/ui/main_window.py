"""Ventana principal: navegación lateral, páginas, barra de progreso y panel de tareas."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDockWidget,
    QFrame,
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
from jobhunter.ui.icons import make_app_icon
from jobhunter.ui.views.applications import ApplicationsView
from jobhunter.ui.views.documents import DocumentsView
from jobhunter.ui.views.inbox import MAX_AGE_DAYS, InboxView
from jobhunter.ui.views.job_detail import JobDetailView
from jobhunter.ui.views.settings import SettingsView
from jobhunter.ui.views.sources import SourcesView
from jobhunter.ui.widgets.navbar import NavBar
from jobhunter.ui.worker import STATE_LABELS, TaskState

AUTO_COMPLETE_MS = 150
# (etiqueta, icono). La ficha de oferta no está en el menú: se abre desde Bandeja o Candidaturas.
PAGES = [("Bandeja", "inbox"), ("Documentos", "file-text"), ("Candidaturas", "kanban"),
         ("Fuentes", "rss"), ("Ajustes", "settings")]  # fmt: skip
NAV_INBOX, NAV_DOCUMENTS, NAV_APPLICATIONS = 0, 1, 2
INBOX_LIMIT = 500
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
        self.b_cancel = QPushButton("Cancelar la tarea en cola")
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
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.nav = NavBar(PAGES)
        self.stack = QStackedWidget()
        self.stack.setObjectName("pages")
        row.addWidget(self._build_sidebar())
        row.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.inbox = InboxView(ctx)
        self.detail = JobDetailView(ctx)
        self.documents = DocumentsView(ctx)
        self.applications = ApplicationsView(ctx)
        self.sources = SourcesView(ctx)
        self.settings = SettingsView(ctx)
        self.sections = [self.inbox, self.documents, self.applications, self.sources, self.settings]
        for page in (*self.sections, self.detail):
            self.stack.addWidget(page)
        self._origin = NAV_INBOX
        self.nav.currentRowChanged.connect(self._go)

        # tareas
        self.dock = QDockWidget("Tareas en segundo plano", self)
        self.dock.setWidget(TaskPanel(ctx))
        self.dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.dock)
        self.dock.hide()

        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setFixedWidth(120)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)  # solo se muestra mientras hay tareas
        self.progress.setAccessibleName("Progreso de las tareas")
        self.task_label = QLabel("Sin tareas")
        self.task_label.setAccessibleName("Tarea actual")
        self.task_label.setMaximumWidth(460)
        self.b_tasks = QPushButton("Tareas")
        self.b_tasks.setObjectName("ghost")
        self.b_tasks.setToolTip("Ver la cola de tareas (Ctrl+T)")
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
        bus.jobsChanged.connect(self.update_counts)
        self.inbox.jobActivated.connect(bus.openJob.emit)
        self.inbox.searchRequested.connect(self.sources.search_now)
        self.inbox.pendingRequested.connect(self.sources.process_pending)
        self.inbox.prepareRequested.connect(self.prepare_job)
        self.inbox.pasteRequested.connect(self.paste_job)
        self.applications.jobActivated.connect(bus.openJob.emit)
        self.detail.openDocuments.connect(bus.openDocuments.emit)
        self.detail.backRequested.connect(self.go_back)
        runner = ctx.runner
        runner.queueChanged.connect(self._update_progress)
        runner.taskProgress.connect(lambda info, msg: self._set_task_text(f"{info.name}: {msg}"))

        for i in range(len(PAGES)):
            sc = QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self)
            sc.activated.connect(lambda i=i: self.nav.setCurrentRow(i))
        for key in ("Esc", "Alt+Left"):
            sc = QShortcut(QKeySequence(key), self.detail)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(self.go_back)
        QShortcut(QKeySequence("F5"), self).activated.connect(self.refresh_all)
        QShortcut(QKeySequence("Ctrl+T"), self).activated.connect(self.b_tasks.toggle)

        self.nav.setCurrentRow(NAV_INBOX)
        self.refresh_all()
        self.inbox.table.setFocus()

    def _build_sidebar(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("sidebar")
        panel.setFixedWidth(220)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 18, 0, 10)
        lay.setSpacing(14)
        brand = QHBoxLayout()
        brand.setContentsMargins(20, 0, 20, 0)
        brand.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(make_app_icon().pixmap(28, 28))
        title = QLabel("JobHunter")
        title.setObjectName("appTitle")
        brand.addWidget(logo)
        brand.addWidget(title, 1)
        lay.addLayout(brand)
        lay.addWidget(self.nav, 1)
        return panel

    # ------------------------------------------------------------------ navegación
    def _go(self, row: int) -> None:
        if row < 0:
            return
        if self.stack.currentWidget() is self.detail:
            self.detail.save_notes()
            self.detail.complete_bar.stop()  # fuera de la ficha no se escucha el portapapeles
        page = self.sections[row]
        self.stack.setCurrentWidget(page)
        if page is self.applications:
            self.applications.refresh()
        elif page is self.sources:
            self.sources.refresh()

    def _open_detail(self) -> None:
        if self.stack.currentWidget() is not self.detail:
            self._origin = max(self.nav.currentRow(), 0)
        self.stack.setCurrentWidget(self.detail)
        self.nav.highlight(self._origin)

    def go_back(self) -> None:
        """Desde la ficha, vuelve a la vista de la que se vino."""
        self.nav.setCurrentRow(self._origin)

    def show_job(self, job_id: int) -> None:
        if self.ctx.backend.mark_viewed(job_id):  # nueva → vista
            self.inbox.refresh()
            self.update_counts()
        self.detail.load(job_id)
        self._open_detail()
        self.detail.desc.setFocus()
        # Con un margen para que la ficha ya esté pintada si la captura tapa la pantalla.
        QTimer.singleShot(AUTO_COMPLETE_MS, self.detail, self.detail.complete_bar.auto)

    def prepare_job(self, job_id: int) -> None:
        self.show_job(job_id)
        self.detail.focus_generate()

    def paste_job(self) -> None:
        self.detail.new_paste()
        self._open_detail()
        self.detail.p_title.setFocus()

    def show_documents(self, job_id: int) -> None:
        self.documents.load(job_id)
        self.nav.setCurrentRow(NAV_DOCUMENTS)

    def refresh_all(self) -> None:
        self.inbox.reload()
        self.applications.refresh()
        self.sources.refresh()
        self.update_counts()

    def update_counts(self) -> None:
        pending, active = self.ctx.backend.nav_counts(MAX_AGE_DAYS)
        self.nav.set_count(NAV_INBOX, pending, limit=INBOX_LIMIT)
        self.nav.set_count(NAV_APPLICATIONS, active)

    # ------------------------------------------------------------------ progreso
    def _set_task_text(self, text: str) -> None:
        metrics = self.task_label.fontMetrics()
        self.task_label.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, 440))
        self.task_label.setToolTip(text)

    def _update_progress(self) -> None:
        active = self.ctx.runner.active()
        self.progress.setVisible(bool(active))
        if not active:
            self.progress.setRange(0, 1)
            self.progress.setValue(1)
            self._set_task_text("Sin tareas")
            self.b_tasks.setText("Tareas")
            return
        self.progress.setRange(0, 0)  # indeterminada: hay trabajo en marcha
        running = next((t for t in active if t.state == TaskState.RUNNING), active[0])
        self._set_task_text(f"{running.name}: {running.message or 'trabajando…'}")
        self.b_tasks.setText(f"Tareas ({len(active)})")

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

