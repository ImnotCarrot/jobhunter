"""Formulario de oferta pegada a mano (InfoJobs, Tecnoempleo, Indeed… no se recolectan)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class PasteOfferForm(QWidget):
    submitted = Signal(bool, bool)  # generar CV, generar carta

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        intro = QLabel(
            "Para ofertas de InfoJobs, Tecnoempleo, Indeed, LinkedIn… (no se recolectan solas): "
            "pega aquí el texto y genera el CV y la carta. El modo, el idioma y la indicación son "
            "los de la tarjeta «Generar documentos».")  # fmt: skip
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        lay.addWidget(intro)
        form = QFormLayout()
        self.p_title = self._field("Título exacto del puesto", "Título del puesto")
        self.p_company = self._field("Nombre exacto de la empresa", "Empresa")
        self.p_url = self._field("Enlace de la oferta (opcional; no se descarga)",
                                 "Enlace de la oferta (opcional)")  # fmt: skip
        form.addRow("Puesto *:", self.p_title)
        form.addRow("Empresa *:", self.p_company)
        form.addRow("Enlace:", self.p_url)
        lay.addLayout(form)
        self.p_text = QPlainTextEdit()
        self.p_text.setPlaceholderText("Pega aquí la descripción completa de la oferta…")
        self.p_text.setAccessibleName("Descripción de la oferta pegada")
        self.p_text.setTabChangesFocus(True)
        lay.addWidget(self.p_text, 1)
        self.p_msg = QLabel()
        self.p_msg.setWordWrap(True)
        lay.addWidget(self.p_msg)
        row = QHBoxLayout()
        row.addStretch(1)
        self.p_add = QPushButton("Solo añadir")
        self.p_cv = QPushButton("Añadir + CV")
        self.p_letter = QPushButton("Añadir + carta")
        self.p_both = QPushButton("Añadir + ambos")
        self.p_both.setObjectName("primary")
        for b, cv, letter in ((self.p_add, False, False), (self.p_cv, True, False),
                              (self.p_letter, False, True), (self.p_both, True, True)):  # fmt: skip
            b.clicked.connect(lambda _=False, c=cv, x=letter: self.submitted.emit(c, x))
            row.addWidget(b)
        lay.addLayout(row)

    @staticmethod
    def _field(placeholder: str, name: str) -> QLineEdit:
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setAccessibleName(name)
        return edit

    def set_busy(self, busy: bool) -> None:
        for b in (self.p_add, self.p_cv, self.p_letter, self.p_both):
            b.setEnabled(not busy)

    def values(self) -> dict[str, str]:
        return {"title": self.p_title.text().strip(), "company": self.p_company.text().strip(),
                "url": self.p_url.text().strip(), "text": self.p_text.toPlainText().strip()}  # fmt: skip

    def clear(self) -> None:
        for w in (self.p_title, self.p_company, self.p_url, self.p_text):
            w.clear()
        self.p_msg.clear()
