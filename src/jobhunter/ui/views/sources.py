"""Fuentes y ejecuciones: estado, errores, «Buscar ahora» y alta de oferta manual."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from jobhunter.services.jobs import RunRow, SourceRow
from jobhunter.ui.common import AppContext, fmt_dt, heading

STATUS_NAME = {"ok": "✓ ok", "partial": "⚠ parcial", "failed": "✗ fallida", "skipped": "– omitida"}


class ManualOfferDialog(QDialog):
    """URL o texto pegado. Si la URL no se puede descargar, pide pegar el texto."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Añadir oferta manual")
        self.resize(640, 480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        form = QFormLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://… (opcional si pegas el texto)")
        self.url.setAccessibleName("URL de la oferta")
        self.title = QLineEdit()
        self.title.setAccessibleName("Título (opcional)")
        self.company = QLineEdit()
        self.company.setAccessibleName("Empresa (opcional)")
        form.addRow("&URL:", self.url)
        form.addRow("&Título:", self.title)
        form.addRow("&Empresa:", self.company)
        lay.addLayout(form)
        self.hint = QLabel("O pega aquí el texto completo de la oferta (LinkedIn, InfoJobs… "
                           "nunca se descargan: pega el texto).")  # fmt: skip
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("Texto de la oferta")
        lay.addWidget(self.text, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("&Añadir")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("&Cancelar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

    def values(self) -> dict[str, str]:
        return {"url": self.url.text().strip(), "text": self.text.toPlainText().strip(),
                "title": self.title.text().strip(), "company": self.company.text().strip()}  # fmt: skip

    def accept(self) -> None:
        v = self.values()
        if not v["url"] and not v["text"]:
            self.hint.setText("⚠ Indica una URL o pega el texto de la oferta.")
            return
        super().accept()


class SourcesView(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(heading("Fuentes y ejecuciones"))
        top.addStretch(1)
        self.b_search = QPushButton("&Buscar ahora")
        self.b_search.setObjectName("primary")
        self.b_search.setAccessibleDescription("Recolecta, analiza y puntúa en segundo plano")
        self.b_search.clicked.connect(self.search_now)
        self.b_manual = QPushButton("Añadir oferta &manual…")
        self.b_manual.clicked.connect(self.add_manual)
        self.b_mail = QPushButton("Importar &alertas del correo")
        self.b_mail.setAccessibleDescription("Lee en solo lectura tu carpeta de alertas de empleo (IMAP)")
        self.b_mail.clicked.connect(self.import_mail)
        top.addWidget(self.b_search)
        top.addWidget(self.b_mail)
        top.addWidget(self.b_manual)
        lay.addLayout(top)

        split = QSplitter(Qt.Orientation.Vertical)
        self.sources = self._table(["Fuente", "Activada", "Ofertas activas", "Última ejecución",
                                    "Resultado", "Traídas", "Nuevas", "Actualizadas"], "Fuentes")  # fmt: skip
        self.runs = self._table(["#", "Fuente", "Inicio", "Fin", "Resultado", "Traídas", "Nuevas",
                                 "Errores"], "Ejecuciones")  # fmt: skip
        self.errors = QPlainTextEdit()
        self.errors.setReadOnly(True)
        self.errors.setAccessibleName("Errores de la ejecución seleccionada")
        self.errors.setPlaceholderText("Selecciona una ejecución para ver sus errores.")
        split.addWidget(self.sources)
        split.addWidget(self.runs)
        split.addWidget(self.errors)
        split.setSizes([220, 260, 120])
        lay.addWidget(split, 1)
        self.runs.itemSelectionChanged.connect(self._show_errors)
        self._runs: list[RunRow] = []
        ctx.bus.jobsChanged.connect(self.refresh)

    def _table(self, headers: list[str], name: str) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setAccessibleName(name)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        t.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        t.horizontalHeader().setStretchLastSection(True)
        return t

    @staticmethod
    def _fill(t: QTableWidget, rows: list[list[str]]) -> None:
        # Sin repintar ni recalcular anchos en cada celda (con ResizeToContents tardaba ~0,5 s);
        # los anchos se ajustan una sola vez al final.
        t.setUpdatesEnabled(False)
        try:
            t.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, val in enumerate(row):
                    t.setItem(i, j, QTableWidgetItem(val))
            t.resizeColumnsToContents()
        finally:
            t.setUpdatesEnabled(True)

    # ------------------------------------------------------------------ datos
    def refresh(self) -> None:
        be = self.ctx.backend
        src: list[SourceRow] = be.sources_overview()
        self._fill(self.sources, [[
            s.name, "sí" if s.enabled else "no", str(s.active_jobs),
            fmt_dt(s.last_run.finished_at) if s.last_run else "nunca",
            STATUS_NAME.get(s.last_run.status, s.last_run.status) if s.last_run else "—",
            str(s.last_run.fetched) if s.last_run else "—",
            str(s.last_run.new) if s.last_run else "—",
            str(s.last_run.updated) if s.last_run else "—",
        ] for s in src])  # fmt: skip
        self._runs = be.runs(50)
        self._fill(self.runs, [[
            str(r.id), r.source, fmt_dt(r.started_at), fmt_dt(r.finished_at),
            STATUS_NAME.get(r.status, r.status), str(r.fetched), str(r.new), str(len(r.errors)),
        ] for r in self._runs])  # fmt: skip
        self._show_errors()

    def _show_errors(self) -> None:
        rows = self.runs.selectionModel().selectedRows() if self.runs.selectionModel() else []
        if not rows:
            self.errors.setPlainText("")
            return
        run = self._runs[rows[0].row()]
        self.errors.setPlainText("\n".join(run.errors) or "Sin errores.")

    # ------------------------------------------------------------------ acciones
    def search_now(self) -> None:
        be = self.ctx.backend

        def done(rep: Any) -> None:
            msg = f"Búsqueda terminada: {rep.new} nueva(s), {rep.analyzed} analizada(s), {rep.scored} puntuada(s)"
            if rep.mail_new:
                msg += f" · {rep.mail_new} del correo"
            if rep.failed:
                msg += f" · fallaron: {', '.join(rep.failed)}"
            if rep.notes:
                msg += f" · {rep.notes[0][:120]}"
            self.ctx.bus.message.emit(msg, 10000)
            self.ctx.bus.jobsChanged.emit()

        self.ctx.run("Buscar ahora", lambda p: be.search_now(p), on_done=done)
        self.ctx.bus.message.emit("Búsqueda en cola…", 3000)

    def import_mail(self) -> None:
        be = self.ctx.backend

        def done(res: Any) -> None:
            self.ctx.bus.message.emit(f"Correo: {res.summary()}", 10000)
            self.ctx.bus.jobsChanged.emit()

        self.ctx.run("Alertas del correo", lambda p: be.import_mail(p), on_done=done)
        self.ctx.bus.message.emit("Lectura del correo en cola…", 3000)

    def add_manual(self) -> None:
        dlg = ManualOfferDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._submit_manual(dlg.values())

    def _submit_manual(self, v: dict[str, str]) -> None:
        be = self.ctx.backend

        def done(res: Any) -> None:
            self.ctx.bus.message.emit(f"{res.verb}: #{res.job_id} {res.title} — {res.company}", 8000)
            self.ctx.bus.jobsChanged.emit()

        def failed(err: str) -> None:
            # p. ej. ManualNeedsText: volver a abrir el diálogo con lo escrito para pegar el texto
            self.ctx.bus.message.emit(f"✗ Oferta manual: {err}", 10000)
            dlg = ManualOfferDialog(self)
            dlg.url.setText(v["url"])
            dlg.title.setText(v["title"])
            dlg.company.setText(v["company"])
            dlg.hint.setText(f"⚠ {err}")
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._submit_manual(dlg.values())

        self.ctx.run("Oferta manual", lambda p: be.add_manual(progress=p, **v),
                     on_done=done, on_error=failed)
