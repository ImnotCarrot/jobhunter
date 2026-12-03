"""Panel de vista rápida de la oferta seleccionada en la Bandeja (solo presentación)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from jobhunter.services.tracking import JobDetail
from jobhunter.ui import theme
from jobhunter.ui.common import REMOTE_NAME, SENIORITY_NAME, STATE_NAME, esc
from jobhunter.ui.icons import icon
from jobhunter.ui.widgets.card import EmptyState
from jobhunter.ui.widgets.chips import ChipRow
from jobhunter.ui.widgets.score_bars import ScoreBreakdown

EXCERPT_CHARS = 1200


def excerpt(text: str, limit: int = EXCERPT_CHARS) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text or "(sin descripción)"
    return text[:limit].rsplit(" ", 1)[0] + "…"


class QuickView(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("panel")
        self.setMinimumWidth(320)
        self.url = ""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)
        self.empty = EmptyState("inbox", "Ninguna oferta seleccionada",
                                "Elige una oferta de la lista para ver su resumen.")  # fmt: skip
        self.pages.addWidget(self.empty)
        content = QWidget()
        self.pages.addWidget(content)
        lay = QVBoxLayout(content)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        # acciones fijas arriba
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.b_interest = self._button("Me interesa", "star", "Atajo: I")
        self.b_discard = self._button("Descartar", "x", "Atajo: D")
        self.b_like = self._button("Like", "thumbs-up", "Atajo: L")
        self.b_dislike = self._button("Dislike", "thumbs-down", "Atajo: K")
        for b in (self.b_like, self.b_dislike):
            b.setCheckable(True)
        for b in (self.b_interest, self.b_discard, self.b_like, self.b_dislike):
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 0, 6, 0)
        body.setSpacing(10)
        self.title = self._label("h2")
        self.company = self._label("company")
        self.link = self._label("muted")
        self.link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.link.setOpenExternalLinks(False)
        self.chips = ChipRow()
        self.score = ScoreBreakdown()
        self.seniority = self._label("muted")
        heading = QLabel("Descripción")
        heading.setObjectName("cardTitle")
        self.excerpt = self._label("")
        self.excerpt.setTextFormat(Qt.TextFormat.PlainText)
        for w in (self.title, self.company, self.link, self.chips, self.score, self.seniority,
                  heading, self.excerpt):  # fmt: skip
            body.addWidget(w)
        body.addStretch(1)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        foot = QHBoxLayout()
        self.b_open = QPushButton("Abrir ficha completa")
        self.b_open.setToolTip("Atajo: Intro")
        self.b_prepare = QPushButton("Preparar CV y carta")
        self.b_prepare.setObjectName("primary")
        foot.addWidget(self.b_open)
        foot.addWidget(self.b_prepare)
        lay.addLayout(foot)
        self.clear()

    @staticmethod
    def _button(text: str, icon_name: str, tip: str) -> QPushButton:
        b = QPushButton(text)
        b.setIcon(icon(icon_name, theme.TEXT_BODY))
        b.setToolTip(tip)
        if text in ("Like", "Dislike"):  # solo icono: el texto queda como nombre accesible
            b.setText("")
            b.setAccessibleName(text)
        return b

    @staticmethod
    def _label(name: str) -> QLabel:
        lab = QLabel()
        lab.setObjectName(name)
        lab.setWordWrap(True)
        lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lab

    def clear(self) -> None:
        self.url = ""
        self.pages.setCurrentIndex(0)

    def show_job(self, d: JobDetail) -> None:
        self.url = d.url
        self.title.setText(d.title)
        self.company.setText(d.company)
        self.link.setText(f'<a href="{esc(d.url)}">Abrir oferta original ↗</a>' if d.url else "")
        self.link.setVisible(bool(d.url))
        chips = [(d.location, "neutral", "Ubicación")] if d.location else []
        if d.remote_type != "unknown":
            chips.append((REMOTE_NAME.get(d.remote_type, d.remote_type),
                          theme.REMOTE_TONE.get(d.remote_type, "neutral"), "Modalidad"))  # fmt: skip
        if d.seniority != "unknown":
            chips.append((SENIORITY_NAME.get(d.seniority, d.seniority),
                          theme.SENIORITY_TONE.get(d.seniority, "neutral"), d.seniority_reason))  # fmt: skip
        chips.append((STATE_NAME.get(d.state, d.state), theme.STATE_TONE.get(d.state, "neutral"),
                      "Estado"))  # fmt: skip
        chips.append((d.source, "neutral", "Fuente"))
        self.chips.set_chips(chips)
        self.score.set_breakdown(d.breakdown)
        self.seniority.setText(f"Seniority: {d.seniority_reason}" if d.seniority_reason else "")
        self.seniority.setVisible(bool(d.seniority_reason))
        self.excerpt.setText(excerpt(d.description))
        self.b_like.setChecked(d.feedback == "like")
        self.b_dislike.setChecked(d.feedback == "dislike")
        self.pages.setCurrentIndex(1)
