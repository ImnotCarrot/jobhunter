"""Detalle de oferta: descripción, requisitos, desglose de puntuación, notas y generación."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from jobhunter.services.tracking import JobDetail
from jobhunter.ui import actions
from jobhunter.ui.common import (
    REMOTE_NAME,
    SENIORITY_NAME,
    STATE_CHOICES,
    STATE_NAME,
    AppContext,
    debounce,
    error_box,
    esc,
    fmt_dt,
    heading,
    open_url,
)

LANG_NAME = {"es": "español", "en": "inglés"}
COMPONENT_NAME = {"skills": "Skills", "embedding": "Similitud con tu CV", "seniority": "Seniority",
                  "location": "Ubicación", "language": "Idioma", "salary": "Salario"}  # fmt: skip


def requirements_html(req: dict[str, Any] | None, meta: dict[str, Any] | None) -> str:
    if not req:
        return "<p>Esta oferta aún no está analizada con el LLM. Al generar un CV se analiza sola.</p>"

    def lst(items: list[str]) -> str:
        return ", ".join(esc(i) for i in items) or "—"

    langs = ", ".join(
        esc(f"{x['lang']}{' ' + x['level'] if x.get('level') else ''}")
        for x in req.get("spoken_languages", [])
    ) or "—"
    years = req.get("min_years_experience")
    sal_min, sal_max = req.get("salary_min"), req.get("salary_max")
    salary = "—" if sal_min is None and sal_max is None else (
        f"{sal_min or '?'}–{sal_max or '?'} {req.get('salary_currency') or ''}"
    )
    out = [
        f"<p><b>Imprescindible:</b> {lst(req.get('must_have_skills', []))}</p>",
        f"<p><b>Deseable:</b> {lst(req.get('nice_to_have_skills', []))}</p>",
        f"<p><b>Años de experiencia:</b> {'—' if years is None else esc(years)} · "
        f"<b>Idiomas:</b> {langs}</p>",
        f"<p><b>Modalidad:</b> {esc(req.get('remote_type'))} · "
        f"{esc(req.get('location') or '—')} · <b>Salario:</b> {esc(salary)}</p>",
        f"<p><b>Palabras clave ATS:</b> {lst(req.get('ats_keywords', []))}</p>",
    ]
    if req.get("noise") not in (None, "none"):
        out.append(f"<p><b>Aviso:</b> oferta {esc(req['noise'])} — "
                   f"{esc(req.get('noise_reason') or '')}</p>")  # fmt: skip
    if req.get("key_responsibilities"):
        out.append("<p><b>Responsabilidades:</b></p><ul>" + "".join(
            f"<li>{esc(r)}</li>" for r in req["key_responsibilities"]) + "</ul>")  # fmt: skip
    if meta:
        out.append(f"<p><small>Análisis: {esc(meta.get('model', '?'))}, prompt "
                   f"{esc(meta.get('prompt_version', '?'))}</small></p>")  # fmt: skip
    return "".join(out)


def breakdown_html(bd: dict[str, Any] | None) -> str:
    if not bd:
        return "<p>Sin puntuación todavía. Pulsa «Buscar ahora» en Fuentes o espera al ranking.</p>"
    if bd.get("excluded"):
        return ("<p><b>Descartada por el filtro duro:</b> "
                + esc("; ".join(bd["excluded"])) + "</p>")  # fmt: skip
    out = [f"<h3>Puntuación: {esc(bd.get('score'))} / 100</h3>"]
    if bd.get("summary"):
        out.append(f"<p>{esc(bd['summary'])}</p>")
    out.append("<table cellpadding='3'>")
    for name, c in (bd.get("components") or {}).items():
        val = "—" if c.get("value") is None else f"{100 * c['value']:.0f}"
        out.append(f"<tr><td><b>{esc(COMPONENT_NAME.get(name, name))}</b></td><td>{val}</td>"
                   f"<td>(peso {c.get('weight', 0):.2f})</td><td>{esc(c.get('text', ''))}</td></tr>")
    out.append("</table>")
    for m in bd.get("multipliers") or []:
        out.append(f"<p>× {esc(m['factor'])}: {esc(m['reason'])}</p>")
    for title, key in (("Imprescindible", "must_have"), ("Deseable", "nice_to_have")):
        groups = bd.get(key) or {}
        if not any(groups.values()):
            continue
        out.append(f"<h4>{title}</h4><ul>")
        for st, label in (("have", "Lo cubres"), ("training", "Solo de formación"),
                          ("related", "Parecido"), ("missing", "Te falta")):  # fmt: skip
            if groups.get(st):
                out.append(f"<li><b>{label}:</b> {', '.join(esc(x) for x in groups[st])}</li>")
        out.append("</ul>")
    return "".join(out)


class JobDetailView(QWidget):
    openDocuments = Signal(int)
    backRequested = Signal()

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.job_id: int | None = None
        self.detail: JobDetail | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)

        self.b_back = QPushButton("← Volver")
        self.b_back.setObjectName("ghost")
        self.b_back.clicked.connect(self.backRequested.emit)
        lay.addWidget(self.b_back, 0, Qt.AlignmentFlag.AlignLeft)
        self.title = heading("Oferta")
        self.meta = QLabel()
        self.meta.setObjectName("muted")
        self.meta.setWordWrap(True)
        self.meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.title)
        lay.addWidget(self.meta)

        row = QHBoxLayout()
        self.b_link = QPushButton("&Abrir oferta original")
        self.b_link.setAccessibleDescription("Abre el enlace en el navegador del sistema")
        self.b_link.clicked.connect(self._open_link)
        self.state = QComboBox()
        self.state.setAccessibleName("Estado de la candidatura")
        for value, label in STATE_CHOICES:
            self.state.addItem(label, value)
        self.state.activated.connect(self._change_state)
        self.b_like = QPushButton("&Like")
        self.b_like.clicked.connect(lambda: self._rate("like"))
        self.b_dislike = QPushButton("Dis&like")
        self.b_dislike.clicked.connect(lambda: self._rate("dislike"))
        row.addWidget(self.b_link)
        row.addWidget(QLabel("Estado:"))
        row.addWidget(self.state)
        row.addWidget(self.b_like)
        row.addWidget(self.b_dislike)
        row.addStretch(1)
        lay.addLayout(row)

        self.tabs = QTabWidget()
        self.desc = QTextBrowser()
        self.desc.setAccessibleName("Descripción de la oferta")
        self.desc.setOpenExternalLinks(False)
        self.req = QTextBrowser()
        self.req.setAccessibleName("Requisitos analizados")
        self.score = QTextBrowser()
        self.score.setAccessibleName("Desglose de la puntuación")
        self.tabs.addTab(self.desc, "&Descripción")
        self.tabs.addTab(self.req, "&Requisitos")
        self.tabs.addTab(self.score, "&Puntuación")
        # Oferta pegada a mano (InfoJobs, Tecnoempleo, Indeed… no se pueden recolectar).
        self.paste_tab = QWidget()
        self._build_paste_tab(self.paste_tab)
        self.tabs.addTab(self.paste_tab, "Pe&gar oferta")
        lay.addWidget(self.tabs, 3)

        notes_box = QGroupBox("Notas")
        nl = QVBoxLayout(notes_box)
        self.notes = QPlainTextEdit()
        self.notes.setAccessibleName("Notas de la candidatura")
        self.notes.setFixedHeight(70)
        nl.addWidget(self.notes)
        lay.addWidget(notes_box)
        self._save_notes = debounce(self, 800, self.save_notes)
        self.notes.textChanged.connect(self._on_notes_edit)
        self._loading = False

        gen = QGroupBox("Documentos")
        gl = QHBoxLayout(gen)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Modo del CV")
        self.mode.addItem("light (solo ordenar)", "light")
        self.mode.addItem("full (reformular)", "full")
        self.lang = QComboBox()
        self.lang.setAccessibleName("Idioma de los documentos")
        self.lang.addItem("Idioma de la oferta", None)
        self.lang.addItem("Español", "es")
        self.lang.addItem("Inglés", "en")
        self.hint = QLineEdit()
        self.hint.setPlaceholderText("Indicación / nota (opcional): «más breve», nombre del recruiter…")
        self.hint.setAccessibleName("Indicación o nota para el CV y la carta")
        self.hint.setMinimumWidth(260)
        self.b_cv = QPushButton("Generar &CV")
        self.b_cv.clicked.connect(self.generate_cv)
        self.b_letter = QPushButton("Generar car&ta")
        self.b_letter.setObjectName("primary")
        self.b_cv.setObjectName("primary")
        self.b_letter.clicked.connect(self.generate_letter)
        self.b_docs = QPushButton("Ver docu&mentos")
        self.b_docs.clicked.connect(lambda: self.job_id and self.openDocuments.emit(self.job_id))
        self.b_ready = QPushButton("Marcar como &lista")
        self.b_ready.clicked.connect(self.mark_ready)
        for w in (QLabel("Modo:"), self.mode, QLabel("Idioma:"), self.lang):
            gl.addWidget(w)
        gl.addWidget(self.hint, 1)
        for b in (self.b_cv, self.b_letter, self.b_docs, self.b_ready):
            gl.addWidget(b)
        lay.addWidget(gen)
        self.doc_status = QLabel()
        lay.addWidget(self.doc_status)

        ctx.bus.documentsChanged.connect(lambda jid: jid == self.job_id and self.load(jid))
        self._set_enabled(False)

    # ------------------------------------------------------------------ oferta pegada
    def _build_paste_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        intro = QLabel(
            "Para ofertas de InfoJobs, Tecnoempleo, Indeed, LinkedIn… (no se recolectan solas): "
            "pega aquí el texto de la oferta y genera el CV y la carta. El modo, el idioma y la "
            "indicación son los de la barra «Documentos» de abajo.")  # fmt: skip
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        lay.addWidget(intro)
        form = QFormLayout()
        self.p_title = QLineEdit()
        self.p_title.setPlaceholderText("Título exacto del puesto")
        self.p_title.setAccessibleName("Título del puesto")
        self.p_company = QLineEdit()
        self.p_company.setPlaceholderText("Nombre exacto de la empresa")
        self.p_company.setAccessibleName("Empresa")
        self.p_url = QLineEdit()
        self.p_url.setPlaceholderText("Enlace de la oferta (opcional; no se descarga)")
        self.p_url.setAccessibleName("Enlace de la oferta (opcional)")
        form.addRow("&Puesto *:", self.p_title)
        form.addRow("&Empresa *:", self.p_company)
        form.addRow("E&nlace:", self.p_url)
        lay.addLayout(form)
        self.p_text = QPlainTextEdit()
        self.p_text.setPlaceholderText("Pega aquí la descripción completa de la oferta…")
        self.p_text.setAccessibleName("Descripción de la oferta pegada")
        lay.addWidget(self.p_text, 1)
        self.p_msg = QLabel()
        self.p_msg.setWordWrap(True)
        lay.addWidget(self.p_msg)
        row = QHBoxLayout()
        self.p_add = QPushButton("Solo &añadir")
        self.p_cv = QPushButton("Añadir y generar C&V")
        self.p_letter = QPushButton("Añadir y generar carta")
        self.p_both = QPushButton("Añadir y generar &ambos")
        self.p_both.setObjectName("primary")
        self.p_add.clicked.connect(lambda: self._submit_paste(cv=False, letter=False))
        self.p_cv.clicked.connect(lambda: self._submit_paste(cv=True, letter=False))
        self.p_letter.clicked.connect(lambda: self._submit_paste(cv=False, letter=True))
        self.p_both.clicked.connect(lambda: self._submit_paste(cv=True, letter=True))
        row.addStretch(1)
        for b in (self.p_add, self.p_cv, self.p_letter, self.p_both):
            row.addWidget(b)
        lay.addLayout(row)

    def _paste_buttons(self, on: bool) -> None:
        for b in (self.p_add, self.p_cv, self.p_letter, self.p_both):
            b.setEnabled(on)

    def paste_values(self) -> dict[str, str]:
        return {"title": self.p_title.text().strip(), "company": self.p_company.text().strip(),
                "url": self.p_url.text().strip(), "text": self.p_text.toPlainText().strip()}  # fmt: skip

    def _submit_paste(self, *, cv: bool, letter: bool) -> None:
        v = self.paste_values()
        missing = [n for n, k in (("el puesto", "title"), ("la empresa", "company"),
                                  ("la descripción", "text")) if not v[k]]  # fmt: skip
        if missing:
            self.p_msg.setText("⚠ Falta " + ", ".join(missing) + ".")
            return
        mode, lang, hint = self._options()
        self.p_msg.setText("Añadiendo la oferta…")
        self._paste_buttons(False)

        def done(res: Any) -> None:
            self._paste_buttons(True)
            self.p_msg.setText("")
            for w in (self.p_title, self.p_company, self.p_url):
                w.clear()
            self.p_text.clear()
            self.ctx.bus.message.emit(f"{res.verb}: #{res.job_id} {res.title} — {res.company}", 6000)
            self.ctx.bus.jobsChanged.emit()
            self.load(res.job_id)
            self.tabs.setCurrentIndex(0)
            if cv:
                actions.generate_cv(self.ctx, res.job_id, mode, lang, hint)
            if letter:
                actions.generate_letter(self.ctx, res.job_id, mode, lang, hint)

        def failed(err: str) -> None:
            self._paste_buttons(True)
            self.p_msg.setText(f"✗ {err}")

        be = self.ctx.backend
        self.ctx.run("Oferta pegada", lambda p: be.add_manual(progress=p, **v),
                     on_done=done, on_error=failed)

    # ------------------------------------------------------------------ carga
    def _set_enabled(self, on: bool) -> None:
        # modo, idioma e indicación quedan siempre activos: también valen para «Pegar oferta».
        for w in (self.b_link, self.state, self.b_like, self.b_dislike, self.notes, self.b_cv,
                  self.b_letter, self.b_docs, self.b_ready):  # fmt: skip
            w.setEnabled(on)

    def focus_generate(self) -> None:
        self.b_cv.setFocus()

    def new_paste(self) -> None:
        self.tabs.setCurrentWidget(self.paste_tab)

    def load(self, job_id: int) -> None:
        if self.job_id is not None and self.job_id != job_id:
            self.save_notes()
        d = self.ctx.backend.job_detail(job_id)
        self.job_id, self.detail = job_id, d
        self._loading = True
        self.title.setText(f"#{d.job_id} {d.title} — {d.company}")
        parts = [d.location or "ubicación desconocida", REMOTE_NAME.get(d.remote_type, ""),
                 f"seniority {SENIORITY_NAME.get(d.seniority, d.seniority)}"
                 + (f" ({d.seniority_reason})" if d.seniority_reason else ""),
                 f"oferta en {LANG_NAME.get(d.offer_language, d.offer_language)}",
                 f"fuente {d.source}", f"publicada {fmt_dt(d.posted_at, False)}",
                 f"vista {fmt_dt(d.first_seen_at, False)}"]  # fmt: skip
        if d.feedback:
            parts.append("tu valoración: " + ("👍" if d.feedback == "like" else "👎"))
        self.meta.setText(" · ".join(p for p in parts if p))
        self.desc.setPlainText(d.description or "(sin descripción)")
        self.req.setHtml(requirements_html(d.requirements, d.analysis_meta))
        self.score.setHtml(breakdown_html(d.breakdown))
        self.notes.setPlainText(d.notes)
        self.state.setCurrentIndex(max(self.state.findData(d.state), 0))
        self.lang.setItemText(
            0, f"Idioma de la oferta ({LANG_NAME.get(d.offer_language, d.offer_language)})")
        self._loading = False
        self._set_enabled(True)
        self._refresh_docs()  # después: decide si «Marcar como lista» está disponible

    def _refresh_docs(self) -> None:
        d = self.detail
        if d is None:
            return
        cv, letter = d.latest("cv"), d.latest("letter")
        self.doc_status.setText(
            f"CV: {cv.label if cv else 'sin generar'} · Carta: {letter.label if letter else 'sin generar'}"
        )
        ok, why = self.ctx.backend.can_mark_ready(d.job_id)
        self.b_ready.setEnabled(ok and d.state != "ready")
        self.b_ready.setToolTip(why or "Marca la candidatura como lista para enviar")

    # ------------------------------------------------------------------ acciones
    def _open_link(self) -> None:
        if self.detail and not open_url(self.detail.url):
            error_box(self, "Enlace", "No se pudo abrir el navegador del sistema.")

    def _change_state(self, *_: Any) -> None:
        if self.job_id is None:
            return
        try:
            self.ctx.backend.set_state(self.job_id, self.state.currentData())
        except Exception as exc:  # noqa: BLE001  mensajes de TrackingError
            error_box(self, "Estado", str(exc))
        self.ctx.bus.jobsChanged.emit()
        self.load(self.job_id)

    def _rate(self, value: str) -> None:
        if self.job_id is None:
            return
        self.ctx.backend.rate(self.job_id, value)
        self.ctx.bus.jobsChanged.emit()
        self.load(self.job_id)

    def _on_notes_edit(self) -> None:
        if not self._loading:
            self._save_notes.start()

    def save_notes(self) -> None:
        self._save_notes.stop()
        if self.job_id is not None and self.detail is not None:
            text = self.notes.toPlainText()
            if text != self.detail.notes:
                self.ctx.backend.set_notes(self.job_id, text)
                self.detail.notes = text

    def mark_ready(self) -> None:
        if self.job_id is None:
            return
        self.save_notes()
        try:
            self.ctx.backend.set_state(self.job_id, "ready")
        except Exception as exc:  # noqa: BLE001
            error_box(self, "No se puede marcar como lista", str(exc))
            return
        self.ctx.bus.message.emit(f"#{self.job_id}: lista para enviar", 4000)
        self.ctx.bus.jobsChanged.emit()
        self.load(self.job_id)

    def _options(self) -> tuple[str, str | None, str]:
        return self.mode.currentData(), self.lang.currentData(), self.hint.text().strip()

    def generate_cv(self) -> None:
        if self.job_id is not None:
            actions.generate_cv(self.ctx, self.job_id, *self._options())

    def generate_letter(self) -> None:
        if self.job_id is not None:
            actions.generate_letter(self.ctx, self.job_id, *self._options())


__all__ = ["JobDetailView", "STATE_NAME"]
