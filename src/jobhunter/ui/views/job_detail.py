"""Ficha de oferta: lectura a la izquierda; encaje, generación y notas a la derecha."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from jobhunter.services.tracking import JobDetail
from jobhunter.ui import actions, theme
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
from jobhunter.ui.icons import icon
from jobhunter.ui.widgets.card import Card, Collapsible
from jobhunter.ui.widgets.chips import ChipRow
from jobhunter.ui.widgets.complete_bar import CompleteBar
from jobhunter.ui.widgets.hint_edit import HintEdit
from jobhunter.ui.widgets.paste_offer import PasteOfferForm
from jobhunter.ui.widgets.score_bars import COMPONENT_NAME, ScoreBreakdown

LANG_NAME = {"es": "español", "en": "inglés"}
SKILL_STATUS = {"have": ("Lo cubres", "success"), "training": ("Solo de formación", "info"),
                "related": ("Parecido", "warning"), "missing": ("Te falta", "danger")}  # fmt: skip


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


def requirement_chips(d: JobDetail) -> list[tuple[str, str, str]]:
    """Requisitos clave como chips; con desglose, coloreados según si los cubres."""
    out: list[tuple[str, str, str]] = []
    bd = d.breakdown or {}
    for key, kind in (("must_have", "Imprescindible"), ("nice_to_have", "Deseable")):
        for status, (label, tone) in SKILL_STATUS.items():
            out += [(x, tone, f"{kind} · {label}") for x in (bd.get(key) or {}).get(status, [])]
    if out:
        return out
    req = d.requirements or {}
    for key, kind in (("must_have_skills", "Imprescindible"), ("nice_to_have_skills", "Deseable")):
        out += [(x, "neutral", kind) for x in req.get(key, [])]
    return out


class JobDetailView(QWidget):
    openDocuments = Signal(int)
    backRequested = Signal()

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.job_id: int | None = None
        self.detail: JobDetail | None = None
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        lay.addLayout(self._build_header())
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_reading())
        split.addWidget(self._build_side())
        split.setStretchFactor(0, 62)
        split.setStretchFactor(1, 38)
        split.setSizes([620, 380])
        lay.addWidget(split, 1)
        ctx.bus.documentsChanged.connect(lambda jid: jid == self.job_id and self.load(jid))
        self._set_enabled(False)

    # ------------------------------------------------------------------ construcción
    def _build_header(self) -> QVBoxLayout:
        lay = QVBoxLayout()
        lay.setSpacing(6)
        top = QHBoxLayout()
        self.b_back = QPushButton("Volver")
        self.b_back.setObjectName("ghost")
        self.b_back.setIcon(icon("arrow-left", theme.MUTED))
        self.b_back.setToolTip("Atajo: Esc")
        self.b_back.clicked.connect(self.backRequested.emit)
        self.id_label = QLabel()
        self.id_label.setObjectName("muted")
        top.addWidget(self.b_back)
        top.addWidget(self.id_label)
        top.addStretch(1)
        self.b_link = QPushButton("Abrir oferta original")
        self.b_link.setIcon(icon("external-link"))
        self.b_link.setAccessibleDescription("Abre el enlace en el navegador del sistema")
        self.b_link.clicked.connect(self._open_link)
        self.state = QComboBox()
        self.state.setAccessibleName("Estado de la candidatura")
        self.state.setMinimumWidth(130)
        for value, label in STATE_CHOICES:
            self.state.addItem(label, value)
        self.state.activated.connect(self._change_state)
        self.b_like = self._feedback_button("Like", "thumbs-up", "like")
        self.b_dislike = self._feedback_button("Dislike", "thumbs-down", "dislike")
        for w in (self.b_link, self.state, self.b_like, self.b_dislike):
            top.addWidget(w)
        lay.addLayout(top)
        self.title = heading("Oferta")
        self.company = QLabel()
        self.company.setObjectName("company")
        self.company.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.badges = ChipRow()
        lay.addWidget(self.title)
        lay.addWidget(self.company)
        lay.addWidget(self.badges)
        return lay

    def _feedback_button(self, name: str, icon_name: str, value: str) -> QPushButton:
        b = QPushButton()
        b.setIcon(icon(icon_name))
        b.setToolTip(name)
        b.setAccessibleName(name)
        b.setCheckable(True)
        b.clicked.connect(lambda: self._rate(value))
        return b

    def _build_reading(self) -> Card:
        card = Card("Descripción")
        self.b_paste = QPushButton("Pegar oferta nueva")
        self.b_paste.setObjectName("ghost")
        self.b_paste.setIcon(icon("clipboard", theme.MUTED))
        self.b_paste.setCheckable(True)
        card.actions.addWidget(self.b_paste)
        self.complete_bar = CompleteBar(self.ctx)
        card.body.addWidget(self.complete_bar)
        self.tabs = QStackedWidget()
        self.desc = QTextBrowser()
        self.desc.setObjectName("reading")
        self.desc.setAccessibleName("Descripción de la oferta")
        self.desc.setOpenExternalLinks(False)
        self.tabs.addWidget(self.desc)
        # Oferta pegada a mano (InfoJobs, Tecnoempleo, Indeed… no se pueden recolectar).
        self.paste_tab = PasteOfferForm()
        self.paste_tab.submitted.connect(lambda cv, letter: self._submit_paste(cv=cv, letter=letter))
        for name in ("p_title", "p_company", "p_url", "p_text", "p_msg", "p_add", "p_cv",
                     "p_letter", "p_both"):  # fmt: skip
            setattr(self, name, getattr(self.paste_tab, name))
        self.tabs.addWidget(self.paste_tab)
        card.body.addWidget(self.tabs, 1)
        self.b_paste.toggled.connect(lambda on: self.tabs.setCurrentIndex(int(on)))
        self.tabs.currentChanged.connect(lambda i: self.b_paste.setChecked(i == 1))
        self.tabs.currentChanged.connect(
            lambda i: self.complete_bar.set_job(None if i == 1 else self.detail))
        return card

    def _build_side(self) -> QScrollArea:
        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 4, 0)
        col.setSpacing(10)

        fit = Card("Encaje y requisitos")
        self.breakdown = ScoreBreakdown()
        self.req_chips = ChipRow()
        self.score = self._detail_browser("Desglose de la puntuación")
        self.req = self._detail_browser("Requisitos analizados")
        fit.body.addWidget(self.breakdown)
        fit.body.addWidget(self.req_chips)
        fit.body.addWidget(Collapsible("Detalle de la puntuación", self.score))
        fit.body.addWidget(Collapsible("Requisitos analizados", self.req))
        col.addWidget(fit)

        gen = Card("Generar documentos")
        selectors = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.setAccessibleName("Modo del CV")
        self.mode.addItem("light (solo ordenar)", "light")
        self.mode.addItem("full (reformular)", "full")
        self.lang = QComboBox()
        self.lang.setAccessibleName("Idioma de los documentos")
        self.lang.addItem("Idioma de la oferta", None)
        self.lang.addItem("Español", "es")
        self.lang.addItem("Inglés", "en")
        for label, combo in (("Modo", self.mode), ("Idioma", self.lang)):
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(10)
            box = QVBoxLayout()
            caption = QLabel(label)
            caption.setObjectName("muted")
            box.addWidget(caption)
            box.addWidget(combo)
            selectors.addLayout(box, 1)
        gen.body.addLayout(selectors)
        self.hint = HintEdit("Indicación / nota (opcional): «más breve», nombre del recruiter…",
                             "Indicación o nota para el CV y la carta")  # fmt: skip
        gen.body.addWidget(self.hint)
        self.doc_status = ChipRow()
        gen.body.addWidget(self.doc_status)
        self.b_cv = QPushButton("Generar CV")
        self.b_letter = QPushButton("Generar carta")
        self.b_docs = QPushButton("Ver documentos")
        self.b_ready = QPushButton("Marcar como lista")
        self.b_cv.setObjectName("primary")
        self.b_letter.setObjectName("primary")
        self.b_cv.clicked.connect(self.generate_cv)
        self.b_letter.clicked.connect(self.generate_letter)
        self.b_docs.clicked.connect(lambda: self.job_id and self.openDocuments.emit(self.job_id))
        self.b_ready.clicked.connect(self.mark_ready)
        for pair in ((self.b_cv, self.b_letter), (self.b_docs, self.b_ready)):
            row = QHBoxLayout()
            for b in pair:
                row.addWidget(b, 1)
            gen.body.addLayout(row)
        col.addWidget(gen)

        notes = Card("Notas personales")
        self.notes = QPlainTextEdit()
        self.notes.setAccessibleName("Notas de la candidatura")
        self.notes.setPlaceholderText("Apuntes rápidos sobre la oferta…")
        self.notes.setTabChangesFocus(True)
        self.notes.setFixedHeight(90)
        notes.body.addWidget(self.notes)
        col.addWidget(notes)
        col.addStretch(1)
        self._save_notes = debounce(self, 800, self.save_notes)
        self.notes.textChanged.connect(self._on_notes_edit)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(340)
        scroll.setWidget(inner)
        return scroll

    @staticmethod
    def _detail_browser(name: str) -> QTextBrowser:
        browser = QTextBrowser()
        browser.setAccessibleName(name)
        browser.setMinimumHeight(240)
        return browser

    # ------------------------------------------------------------------ oferta pegada
    def paste_values(self) -> dict[str, str]:
        return self.paste_tab.values()

    def _submit_paste(self, *, cv: bool, letter: bool) -> None:
        v = self.paste_values()
        missing = [n for n, k in (("el puesto", "title"), ("la empresa", "company"),
                                  ("la descripción", "text")) if not v[k]]  # fmt: skip
        if missing:
            self.p_msg.setText("⚠ Falta " + ", ".join(missing) + ".")
            return
        mode, lang, hint = self._options()
        self.p_msg.setText("Añadiendo la oferta…")
        self.paste_tab.set_busy(True)

        def done(res: Any) -> None:
            self.paste_tab.set_busy(False)
            self.paste_tab.clear()
            self.ctx.bus.message.emit(f"{res.verb}: #{res.job_id} {res.title} — {res.company}", 6000)
            self.ctx.bus.jobsChanged.emit()
            self.load(res.job_id)
            self.tabs.setCurrentIndex(0)
            if cv:
                actions.generate_cv(self.ctx, res.job_id, mode, lang, hint)
            if letter:
                actions.generate_letter(self.ctx, res.job_id, mode, lang, hint)

        def failed(err: str) -> None:
            self.paste_tab.set_busy(False)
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
        """Ficha vacía en modo «pegar oferta»."""
        self.save_notes()
        self.complete_bar.set_job(None)
        self.job_id, self.detail = None, None
        self._loading = True
        self.id_label.clear()
        self.title.setText("Nueva oferta")
        self.company.clear()
        self.badges.set_chips([])
        self.desc.clear()
        self.breakdown.set_breakdown(None)
        self.req_chips.set_chips([])
        self.score.clear()
        self.req.clear()
        self.notes.clear()
        self.doc_status.set_chips([])
        self.lang.setItemText(0, "Idioma de la oferta")
        self.b_like.setChecked(False)
        self.b_dislike.setChecked(False)
        self._loading = False
        self._set_enabled(False)
        self.tabs.setCurrentWidget(self.paste_tab)

    def load(self, job_id: int) -> None:
        changed = self.job_id != job_id
        if changed:
            self.save_notes()
        d = self.ctx.backend.job_detail(job_id)
        self.job_id, self.detail = job_id, d
        self._loading = True
        self.id_label.setText(f"#{d.job_id}")
        self.title.setText(d.title)
        self.company.setText(d.company)
        self.badges.set_chips(self._header_chips(d))
        self._set_description(d.description or "(sin descripción)")
        self.complete_bar.set_job(d)
        self.breakdown.set_breakdown(d.breakdown)
        self.req_chips.set_chips(requirement_chips(d))
        self.req.setHtml(requirements_html(d.requirements, d.analysis_meta))
        self.score.setHtml(breakdown_html(d.breakdown))
        if changed or self.notes.toPlainText() != d.notes and not self._save_notes.isActive():
            self.notes.setPlainText(d.notes)
        self.state.setCurrentIndex(max(self.state.findData(d.state), 0))
        self.lang.setItemText(
            0, f"De la oferta ({LANG_NAME.get(d.offer_language, d.offer_language)})")
        self.b_like.setChecked(d.feedback == "like")
        self.b_dislike.setChecked(d.feedback == "dislike")
        self._loading = False
        self._set_enabled(True)
        if changed:
            self.tabs.setCurrentIndex(0)
        self._refresh_docs()  # después: decide si «Marcar como lista» está disponible

    @staticmethod
    def _header_chips(d: JobDetail) -> list[tuple[str, str, str]]:
        chips = [(d.location or "Ubicación desconocida", "neutral", "Ubicación")]
        if d.remote_type != "unknown":
            chips.append((REMOTE_NAME.get(d.remote_type, d.remote_type),
                          theme.REMOTE_TONE.get(d.remote_type, "neutral"), "Modalidad"))  # fmt: skip
        seniority = "—" if d.seniority == "unknown" else SENIORITY_NAME.get(d.seniority, d.seniority)
        chips.append((f"Seniority: {seniority}", theme.SENIORITY_TONE.get(d.seniority, "neutral"),
                      d.seniority_reason or "Seniority"))  # fmt: skip
        chips += [
            (f"En {LANG_NAME.get(d.offer_language, d.offer_language)}", "neutral", "Idioma"),
            (d.source, "neutral", "Fuente"),
            (f"Publicada {fmt_dt(d.posted_at, False)}", "neutral", "Fecha de publicación"),
            (f"Vista {fmt_dt(d.first_seen_at, False)}", "neutral", "Vista por primera vez"),
        ]
        return chips

    def _set_description(self, text: str) -> None:
        self.desc.setPlainText(text)
        cursor = self.desc.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        fmt = QTextBlockFormat()
        fmt.setLineHeight(135.0, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.mergeBlockFormat(fmt)

    def _refresh_docs(self) -> None:
        d = self.detail
        if d is None:
            return
        chips = []
        for kind, name in (("cv", "CV"), ("letter", "Carta")):
            doc = d.latest(kind)
            chips.append((f"{name}: {doc.label if doc else 'sin generar'}",
                          "success" if doc else "neutral", ""))  # fmt: skip
        self.doc_status.set_chips(chips)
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
