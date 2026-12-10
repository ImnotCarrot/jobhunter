"""Documentos: visor PDF, diff, informe de validación, edición con revalidación en vivo."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from jobhunter.ui import actions, theme
from jobhunter.ui.common import (
    STATE_NAME,
    AppContext,
    ViolationList,
    debounce,
    error_box,
    heading,
    open_path,
    report_violations,
)
from jobhunter.ui.icons import icon
from jobhunter.ui.widgets.card import Card
from jobhunter.ui.widgets.hint_edit import HintEdit
from jobhunter.ui.widgets.pdf_view import PdfPanel
from jobhunter.ui.widgets.segmented import SegmentedControl

KIND_NAME = {"summary": "Resumen", "bullet": "Bullet", "description": "Proyecto"}


class DocumentsView(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.job_id: int | None = None
        self.cv_editor: Any = None
        self.letter_check: Any = None
        self.cv_edits: dict[str, str] = {}
        self._cur_path: str | None = None
        self._letter_orig = ""

        outer = QHBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 14)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_list())
        split.addWidget(self._build_center())
        split.addWidget(self._build_inspector())
        split.setStretchFactor(1, 1)
        split.setSizes([240, 640, 330])
        outer.addWidget(split)

        def on_changed(jid: int) -> None:
            self.refresh_list()
            if jid == self.job_id:
                self.load(jid)

        ctx.bus.documentsChanged.connect(on_changed)
        self._enable(False)
        self.refresh_list()

    def refresh_list(self) -> None:
        """Rellena la lista lateral y selecciona la oferta actual (o la más reciente)."""
        jobs = self.ctx.backend.documented_jobs()
        self.job_list.blockSignals(True)
        self.job_list.clear()
        current = None
        for jid, label, has_cv, has_letter in jobs:
            tags = " · ".join(t for t, ok in (("CV", has_cv), ("Carta", has_letter)) if ok)
            title, _, company = label.rpartition(" — ")
            it = QListWidgetItem(f"{title or label}\n{company}\n#{jid} · {tags}")
            it.setToolTip(label)
            it.setData(Qt.ItemDataRole.UserRole, jid)
            self.job_list.addItem(it)
            if jid == self.job_id:
                current = it
        if current is not None:
            self.job_list.setCurrentItem(current)
        self.job_list.blockSignals(False)
        if self.job_id is None and jobs:
            self.job_list.setCurrentRow(0)  # dispara _pick_job -> carga la más reciente

    def _pick_job(self, cur: QListWidgetItem | None, prev: QListWidgetItem | None) -> None:
        if cur is not None:
            jid = cur.data(Qt.ItemDataRole.UserRole)
            if jid != self.job_id:
                self.load(jid)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_list()

    # ------------------------------------------------------------------ construcción
    def _build_list(self) -> QWidget:
        side = QWidget()
        side.setMinimumWidth(200)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(heading("Generados", 2))
        self.job_list = QListWidget()
        self.job_list.setAccessibleName("Ofertas con documentos generados")
        self.job_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.job_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.job_list.currentItemChanged.connect(self._pick_job)
        lay.addWidget(self.job_list, 1)
        return side

    def _build_center(self) -> QWidget:
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = heading("Documentos")
        self.subtitle = QLabel("Elige una oferta de la lista o genera un CV desde su ficha.")
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(True)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        top.addLayout(titles, 1)

        self.b_files = QToolButton()
        self.b_files.setObjectName("menu")
        self.b_files.setText("Abrir")
        self.b_files.setIcon(icon("folder"))
        self.b_files.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.b_files.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.b_files.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        menu = QMenu(self.b_files)
        self.a_folder = menu.addAction("Abrir carpeta", self.open_folder)
        self.a_open_cv = menu.addAction("CV (PDF)", lambda: self._open("cv_pdf"))
        self.a_open_letter = menu.addAction("Carta (PDF)", lambda: self._open("letter_pdf"))
        self.a_open_docx = menu.addAction("Carta (DOCX)", lambda: self._open("letter_docx"))
        self.b_files.setMenu(menu)
        self.b_ready = QPushButton("Marcar como lista")
        self.b_ready.setObjectName("primary")
        self.b_ready.setIcon(icon("check", "#FFFFFF"))
        self.b_ready.clicked.connect(self.mark_ready)
        top.addWidget(self.b_files, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.b_ready, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)

        self.tabs = QTabWidget()
        self.cv_pdf = PdfPanel("CV en PDF")
        self.letter_pdf = PdfPanel("Carta en PDF")
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setAccessibleName("Diferencias con el CV maestro")
        self.tabs.addTab(self.cv_pdf, "CV")
        self.tabs.addTab(self.letter_pdf, "Carta")
        self.tabs.addTab(self.diff, "Diff con el maestro")
        self.tabs.addTab(self._build_cv_editor(), "Editar CV")
        self.tabs.addTab(self._build_letter_editor(), "Editar carta")
        # al cambiar de documento, el inspector muestra su validación
        self.tabs.currentChanged.connect(
            lambda i: self.report_switch.set_mode("letter" if i in (1, 4) else "cv"))
        lay.addWidget(self.tabs, 1)
        return body

    def _build_inspector(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(320)
        panel.setMaximumWidth(380)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        validation = Card("Validación", padding=14)
        self.report_switch = SegmentedControl([("cv", "CV"), ("letter", "Carta")])
        validation.actions.addWidget(self.report_switch)
        self.reports = QStackedWidget()
        self.cv_report = ViolationList(compact=True)
        self.letter_report = ViolationList(compact=True)
        self.cv_report_box = self._report_tab(self.cv_report)
        self.letter_report_box = self._report_tab(self.letter_report)
        self.reports.addWidget(self.cv_report_box)
        self.reports.addWidget(self.letter_report_box)
        self.report_switch.changed.connect(
            lambda key: self.reports.setCurrentIndex(int(key == "letter")))
        validation.body.addWidget(self.reports, 1)
        lay.addWidget(validation, 1)

        regen = Card("Regenerar", padding=14)
        row = QHBoxLayout()
        caption = QLabel("Modo CV")
        caption.setObjectName("muted")
        self.mode = QComboBox()
        self.mode.setAccessibleName("Modo del CV")
        self.mode.addItem("light", "light")
        self.mode.addItem("full", "full")
        row.addWidget(caption)
        row.addWidget(self.mode, 1)
        regen.body.addLayout(row)
        self.hint = HintEdit("Indicación («más breve», «destaca el proyecto final»…)",
                             "Indicación para regenerar")  # fmt: skip
        regen.body.addWidget(self.hint)
        buttons = QHBoxLayout()
        self.b_regen_cv = QPushButton("Regenerar CV")
        self.b_regen_cv.setIcon(icon("refresh", theme.TEXT_BODY))
        self.b_regen_cv.clicked.connect(self.regenerate_cv)
        self.b_regen_letter = QPushButton("Regenerar carta")
        self.b_regen_letter.setIcon(icon("refresh", theme.TEXT_BODY))
        self.b_regen_letter.clicked.connect(self.regenerate_letter)
        buttons.addWidget(self.b_regen_cv)
        buttons.addWidget(self.b_regen_letter)
        regen.body.addLayout(buttons)
        lay.addWidget(regen)
        return panel

    def _report_tab(self, lst: ViolationList) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        label = QLabel("Sin informe.")
        label.setObjectName("summary")
        label.setWordWrap(True)
        detail = QLabel()
        detail.setObjectName("muted")
        detail.setWordWrap(True)
        detail.setTextFormat(Qt.TextFormat.PlainText)
        detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lst.currentItemChanged.connect(
            lambda cur, _prev: detail.setText(cur.toolTip(0) if cur is not None else ""))
        v.addWidget(label)
        v.addWidget(lst, 1)
        v.addWidget(detail)
        w.summary = label  # type: ignore[attr-defined]
        return w

    def _build_cv_editor(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        intro = QLabel(
            "Edita el resumen o un bullet. La revalidación es un aviso: tú respondes de lo que escribes.")  # fmt: skip
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        v.addWidget(intro)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.cv_list = QListWidget()
        self.cv_list.setAccessibleName("Textos editables del CV")
        self.cv_list.currentItemChanged.connect(self._select_cv_text)
        split.addWidget(self.cv_list)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.cv_text = QPlainTextEdit()
        self.cv_text.setAccessibleName("Texto del CV")
        self.cv_live = ViolationList()
        self.cv_live.setAccessibleName("Avisos del texto editado")
        self.b_export_cv = QPushButton("Exportar CV editado")
        self.b_export_cv.setObjectName("primary")
        self.b_export_cv.clicked.connect(self.export_cv)
        rv.addWidget(self.cv_text, 2)
        rv.addWidget(self.cv_live, 1)
        rv.addWidget(self.b_export_cv)
        split.addWidget(right)
        split.setSizes([300, 600])
        v.addWidget(split, 1)
        self._cv_live_timer = debounce(self, 500, self._check_cv_text)
        self.cv_text.textChanged.connect(self._cv_text_changed)
        return w

    def _build_letter_editor(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.letter_info = QLabel(
            "Saludo, párrafos y despedida separados por líneas en blanco. Las frases con ⟦…⟧ no pasaron la validación.")
        self.letter_info.setWordWrap(True)
        v.addWidget(self.letter_info)
        self.letter_text = QPlainTextEdit()
        self.letter_text.setAccessibleName("Texto de la carta")
        self.letter_live = ViolationList()
        self.letter_live.setAccessibleName("Avisos de la carta editada")
        self.letter_words = QLabel()
        self.b_export_letter = QPushButton("Guardar y exportar carta")
        self.b_export_letter.setObjectName("primary")
        self.b_export_letter.clicked.connect(self.export_letter)
        v.addWidget(self.letter_text, 2)
        v.addWidget(self.letter_words)
        v.addWidget(self.letter_live, 1)
        v.addWidget(self.b_export_letter)
        self._letter_timer = debounce(self, 600, self._check_letter)
        self.letter_text.textChanged.connect(self._letter_timer.start)
        return w

    # ------------------------------------------------------------------ carga
    def _enable(self, on: bool) -> None:
        for w in (self.b_regen_cv, self.b_regen_letter, self.b_files, self.a_folder, self.a_open_cv,
                  self.a_open_letter, self.a_open_docx, self.b_ready, self.mode, self.hint):  # fmt: skip
            w.setEnabled(on)

    def load(self, job_id: int) -> None:
        be = self.ctx.backend
        self.job_id = job_id
        d = be.job_detail(job_id)
        self.title.setText(d.title)
        cv, letter = d.latest("cv"), d.latest("letter")
        self.subtitle.setText(
            f"#{d.job_id} · {d.company} · "
            f"CV: {cv.label if cv else 'sin generar'} · Carta: {letter.label if letter else 'sin generar'}"
            f" · Estado: {STATE_NAME.get(d.state, d.state)}")  # fmt: skip
        files = be.output_files(job_id)
        self.cv_pdf.load(files.get("cv_pdf"))
        self.letter_pdf.load(files.get("letter_pdf"))
        self.diff.setPlainText(be.cv_diff(job_id) or "Sin diff: genera primero el CV.")
        reps = be.reports(job_id)
        self._show_report(self.cv_report, self.cv_report_box, reps["cv"], "CV")
        self._show_report(self.letter_report, self.letter_report_box, reps["letter"], "carta")
        self._load_cv_editor()
        self._load_letter_editor()
        for key, b in (("cv_pdf", self.a_open_cv), ("letter_pdf", self.a_open_letter),
                       ("letter_docx", self.a_open_docx)):  # fmt: skip
            b.setEnabled(files.get(key) is not None)
        ok, why = be.can_mark_ready(job_id)
        self.b_ready.setEnabled(ok and d.state != "ready")
        self.b_ready.setToolTip(why or "Marca la candidatura como lista para enviar")
        for w in (self.b_regen_cv, self.b_regen_letter, self.b_files, self.a_folder, self.mode,
                  self.hint):  # fmt: skip
            w.setEnabled(True)

    def _show_report(self, lst: ViolationList, box: QWidget, report: dict | None, what: str) -> None:
        n = lst.set_violations(report_violations(report))
        label: QLabel = box.summary  # type: ignore[attr-defined]
        if not report:
            label.setText(f"Todavía no hay informe de la {what}.")
            return
        val = report.get("validation") or {}
        errs, warns = len(val.get("errors", [])), len(val.get("warnings", []))
        if report.get("exported") is False:
            label.setText(f"✗ Bloqueado: {errs} error(es), {warns} aviso(s). No se exportó el PDF.")
        else:
            extra = " (editado a mano)" if report.get("edited_by_hand") or report.get("edited_by_user") else ""
            label.setText(f"✓ Validación superada{extra}: {warns} aviso(s).")
        if n == 0:
            label.setText(label.text() + " Sin violaciones.")

    def _load_cv_editor(self) -> None:
        self.cv_list.clear()
        self.cv_edits.clear()
        self._cur_path = None
        self.cv_text.clear()
        self.cv_live.clear()
        self.cv_editor = None
        try:
            ed = self.ctx.backend.open_cv_editor(self.job_id)
        except Exception as exc:  # noqa: BLE001  TailorError: aún no hay CV
            self.cv_list.addItem(QListWidgetItem(str(exc)))
            self.cv_list.setEnabled(False)
            self.cv_text.setEnabled(False)
            self.b_export_cv.setEnabled(False)
            return
        self.cv_editor = ed
        self.cv_list.setEnabled(True)
        self.cv_text.setEnabled(True)
        self.b_export_cv.setEnabled(True)
        for path, kind, text in ed.texts():
            item = QListWidgetItem(f"{KIND_NAME.get(kind, kind)} · {text[:70]}")
            item.setData(Qt.ItemDataRole.UserRole, (path, text))
            item.setToolTip(path)
            self.cv_list.addItem(item)
        if self.cv_list.count():
            self.cv_list.setCurrentRow(0)

    def _load_letter_editor(self) -> None:
        self.letter_check = None
        self.letter_live.clear()
        text = self.ctx.backend.letter_text(self.job_id)
        enabled = text is not None
        self.letter_text.setEnabled(enabled)
        self.b_export_letter.setEnabled(enabled)
        if not enabled:
            self.letter_text.setPlainText("")
            self.letter_words.setText("Todavía no hay carta: genérala desde la ficha de la oferta.")
            return
        self._letter_orig = text
        self.letter_text.setPlainText(text)
        try:
            self.letter_check = self.ctx.backend.letter_checker(self.job_id)
        except Exception as exc:  # noqa: BLE001
            self.letter_words.setText(f"Sin revalidación en vivo: {exc}")
            return
        self._check_letter()

    # ------------------------------------------------------------------ edición CV
    def _select_cv_text(self, cur: QListWidgetItem | None, prev: QListWidgetItem | None) -> None:
        self._store_current_cv_text()
        if cur is None:
            return
        path, text = cur.data(Qt.ItemDataRole.UserRole)
        self._cur_path = path
        self.cv_text.blockSignals(True)
        self.cv_text.setPlainText(self.cv_edits.get(path, text))
        self.cv_text.blockSignals(False)
        self._check_cv_text()

    def _store_current_cv_text(self) -> None:
        if self._cur_path is None:
            return
        for i in range(self.cv_list.count()):
            it = self.cv_list.item(i)
            data = it.data(Qt.ItemDataRole.UserRole)
            if data and data[0] == self._cur_path:
                new = " ".join(self.cv_text.toPlainText().split())
                if new and new != " ".join(data[1].split()):
                    self.cv_edits[self._cur_path] = new
                else:
                    self.cv_edits.pop(self._cur_path, None)
                f = it.font()
                f.setBold(self._cur_path in self.cv_edits)
                it.setFont(f)
                return

    def _cv_text_changed(self) -> None:
        self._cv_live_timer.start()

    def _check_cv_text(self) -> None:
        if self.cv_editor is None or self._cur_path is None:
            return
        self._store_current_cv_text()
        text = self.cv_text.toPlainText()
        try:
            violations = self.cv_editor.check(self._cur_path, text)
        except KeyError:
            return
        for v in violations:
            v.severity = "warning"
        self.cv_live.set_violations(violations)

    def export_cv(self) -> None:
        if self.cv_editor is None or self.job_id is None:
            return
        self._store_current_cv_text()
        if not self.cv_edits:
            error_box(self, "Exportar CV", "No has cambiado ningún texto.")
            return
        jid, ed, edits = self.job_id, self.cv_editor, dict(self.cv_edits)

        def done(out: Any) -> None:
            self.ctx.bus.message.emit(
                f"CV de #{jid} exportado (v{out.version}, {len(out.report.warnings)} aviso(s))", 6000)
            self.ctx.bus.documentsChanged.emit(jid)
            self.ctx.bus.jobsChanged.emit()

        self.ctx.run(f"CV editado · #{jid}", lambda p: self.ctx.backend.export_manual_cv(ed, edits, p),
                     on_done=done)

    # ------------------------------------------------------------------ edición carta
    def _check_letter(self) -> None:
        text = self.letter_text.toPlainText()
        words = len(text.split())
        if self.letter_check is None:
            self.letter_words.setText(f"{words} palabras (con saludo y despedida)")
            return
        rep = self.letter_check(text)
        self.letter_live.set_violations(rep.violations)
        self.letter_words.setText(
            f"{words} palabras (con saludo y despedida) · {len(rep.violations)} aviso(s)")

    def export_letter(self) -> None:
        if self.job_id is None:
            return
        jid = self.job_id
        text = self.letter_text.toPlainText()
        try:
            self.ctx.backend.save_letter_text(jid, text)
        except Exception as exc:  # noqa: BLE001  LetterError
            error_box(self, "Carta", str(exc))
            return

        def done(out: Any) -> None:
            self.ctx.bus.message.emit(
                f"Carta de #{jid} exportada (v{out.version}, {len(out.report.warnings)} aviso(s))", 6000)
            self.ctx.bus.documentsChanged.emit(jid)
            self.ctx.bus.jobsChanged.emit()

        self.ctx.run(f"Exportar carta · #{jid}", lambda p: self.ctx.backend.export_letter(jid, p),
                     on_done=done)

    # ------------------------------------------------------------------ acciones
    def regenerate_cv(self) -> None:
        if self.job_id is not None:
            actions.generate_cv(self.ctx, self.job_id, self.mode.currentData(), None,
                                self.hint.text().strip())  # fmt: skip

    def regenerate_letter(self) -> None:
        if self.job_id is not None:
            actions.generate_letter(self.ctx, self.job_id, self.mode.currentData(), None,
                                    self.hint.text().strip())  # fmt: skip

    def open_folder(self) -> None:
        if self.job_id is not None and not open_path(self.ctx.backend.output_files(self.job_id).folder):
            error_box(self, "Carpeta", "No se pudo abrir la carpeta.")

    def _open(self, key: str) -> None:
        if self.job_id is None:
            return
        p = self.ctx.backend.output_files(self.job_id).get(key)
        if p is not None:
            open_path(p)

    def mark_ready(self) -> None:
        if self.job_id is None:
            return
        try:
            self.ctx.backend.set_state(self.job_id, "ready")
        except Exception as exc:  # noqa: BLE001
            error_box(self, "No se puede marcar como lista", str(exc))
            return
        self.ctx.bus.message.emit(f"#{self.job_id}: lista para enviar", 4000)
        self.ctx.bus.jobsChanged.emit()
        self.load(self.job_id)
