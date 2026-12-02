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


class CompanyDiscoverDialog(QDialog):
    """Nombre de empresa (y, opcional, su web) para buscar su ATS público."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Buscar empresa")
        self.resize(520, 200)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setAccessibleName("Nombre de la empresa")
        self.site = QLineEdit()
        self.site.setPlaceholderText("https://empresa.com (opcional: busca enlaces a su ATS)")
        self.site.setAccessibleName("Web de la empresa (opcional)")
        form.addRow("&Empresa:", self.name)
        form.addRow("&Web:", self.site)
        lay.addLayout(form)
        self.hint = QLabel("Prueba variantes del nombre contra Greenhouse, Lever, Ashby, Recruitee, "
                           "Workable, Personio y SmartRecruiters. No se guarda nada hasta que lo confirmes.")  # fmt: skip
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("&Buscar")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("&Cancelar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

    def accept(self) -> None:
        if not self.name.text().strip():
            self.hint.setText("⚠ Escribe el nombre de la empresa.")
            return
        super().accept()


class DiscoverResultsDialog(QDialog):
    """Resultados de la búsqueda: el usuario elige cuál añadir a companies.yaml."""

    def __init__(self, company: str, report: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Resultados para «{company}»")
        self.resize(760, 380)
        self.report = report
        lay = QVBoxLayout(self)
        self.table = QTableWidget(len(report.hits), 5)
        self.table.setHorizontalHeaderLabels(["ATS", "Slug", "Ofertas", "España/remoto", "Ejemplos"])
        self.table.setAccessibleName("Resultados de la búsqueda de empresa")
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for i, h in enumerate(report.hits):
            who = f" (la API dice «{h.api_company_name}»)" if h.api_company_name else ""
            for j, v in enumerate([h.ats, h.slug, f"{h.count}{'' if h.complete else '+'}",
                                   str(h.spain_or_remote), "; ".join(h.sample_titles) + who]):  # fmt: skip
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)
        self.info = QLabel("" if report.hits else
                           f"Sin resultados en {report.tried} pruebas. Prueba con la web de la "
                           "empresa o usa la fuente Manual.")  # fmt: skip
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.b_add = self.buttons.addButton("&Añadir a companies.yaml…",
                                            QDialogButtonBox.ButtonRole.AcceptRole)
        self.b_add.setEnabled(False)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText("&Cerrar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.table.itemSelectionChanged.connect(
            lambda: self.b_add.setEnabled(bool(self.table.selectionModel().selectedRows())))
        if report.hits:
            self.table.selectRow(0)

    def selected(self) -> Any | None:
        rows = self.table.selectionModel().selectedRows()
        return self.report.hits[rows[0].row()] if rows else None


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
        self.b_company = QPushButton("Buscar &empresa…")
        self.b_company.setAccessibleDescription("Busca el tablero de empleo (ATS) de una empresa")
        self.b_company.clicked.connect(self.discover_company)
        self.b_mail = QPushButton("Importar &alertas del correo")
        self.b_mail.setAccessibleDescription("Lee en solo lectura tu carpeta de alertas de empleo (IMAP)")
        self.b_mail.clicked.connect(self.import_mail)
        top.addWidget(self.b_search)
        top.addWidget(self.b_mail)
        top.addWidget(self.b_company)
        top.addWidget(self.b_manual)
        lay.addLayout(top)

        split = QSplitter(Qt.Orientation.Vertical)
        self.sources = self._table(["Fuente", "Activada", "Ofertas activas", "Última ejecución",
                                    "Resultado", "Traídas", "Nuevas", "Actualizadas", "Nota"], "Fuentes")  # fmt: skip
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
            s.note,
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
    def search_now(self, *_: Any, auto: bool = False) -> None:
        if any(t.name == "Buscar ahora" for t in self.ctx.runner.active()):
            self.ctx.bus.message.emit("Ya hay una búsqueda en curso", 3000)
            return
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

        self.ctx.run("Buscar ahora", lambda p: be.search_now(p, auto=auto), on_done=done)
        self.ctx.bus.message.emit("Búsqueda en cola…", 3000)

    def discover_company(self) -> None:
        dlg = CompanyDiscoverDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name, site = dlg.name.text().strip(), dlg.site.text().strip()
        be = self.ctx.backend

        def done(rep: Any) -> None:
            self.ctx.bus.message.emit(f"Búsqueda de «{name}»: {len(rep.hits)} resultado(s)", 6000)
            res = DiscoverResultsDialog(name, rep, self)
            if res.exec() != QDialog.DialogCode.Accepted or (hit := res.selected()) is None:
                return
            self._add_company(name, hit)

        self.ctx.run("Buscar empresa", lambda p: be.discover_company(name, site, p), on_done=done)
        self.ctx.bus.message.emit("Buscando la empresa en segundo plano…", 3000)

    def _add_company(self, name: str, hit: Any) -> None:
        from PySide6.QtWidgets import QMessageBox

        r = QMessageBox.question(
            self, "Añadir empresa",
            f"¿Añadir «{name}» ({hit.ats}/{hit.slug}, {hit.count} ofertas) a config/companies.yaml?\n"
            "Comprueba antes que las ofertas son de esa empresa.",
        )  # fmt: skip
        if r != QMessageBox.StandardButton.Yes:
            return
        try:
            self.ctx.backend.add_company(name, hit.ats, hit.slug)
        except Exception as exc:  # noqa: BLE001  (ConfigError: duplicada, YAML inválido…)
            self.ctx.bus.message.emit(f"✗ {exc}", 10000)
            return
        self.ctx.bus.message.emit(f"✓ {name} añadida; se usará en la próxima búsqueda", 8000)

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
