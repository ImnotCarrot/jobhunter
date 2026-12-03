"""Aviso de descripción recortada y captura asistida desde el portapapeles.

«Abrir y completar» abre la oferta en mi navegador y escucha el portapapeles solo hasta que
copio un texto que contiene el comienzo de esa oferta (o cancelo, o cambio de oferta). El texto
copiado no se guarda ni se registra si no es de la oferta.
"""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from jobhunter.pipeline.complete import CompletionError
from jobhunter.services.tracking import JobDetail
from jobhunter.ui import actions
from jobhunter.ui.common import AppContext, open_url

IDLE = ("Descripción recortada: la fuente solo entrega el comienzo. Ábrela en tu navegador y "
        "copia la oferta para completarla.")  # fmt: skip
ARMED = ("Esperando el texto: en el navegador pulsa Ctrl+A y Ctrl+C (o selecciona solo la "
         "oferta). Se completa sola al reconocerla.")  # fmt: skip
MIN_CLIP = 100  # copias más cortas (una palabra, un enlace) se ignoran sin avisar


class CompleteBar(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.detail: JobDetail | None = None
        self._armed = False
        self._rejected = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setObjectName("muted")
        lay.addWidget(self.message)
        row = QHBoxLayout()
        self.b_start = QPushButton("Abrir y completar")
        self.b_start.setObjectName("primary")
        self.b_read = QPushButton("Leer portapapeles")
        self.b_force = QPushButton("Usar el texto igualmente")
        self.b_cancel = QPushButton("Cancelar")
        self.b_cancel.setObjectName("ghost")
        self.b_start.clicked.connect(self.start)
        self.b_read.clicked.connect(self.read_clipboard)
        self.b_force.clicked.connect(self.force)
        self.b_cancel.clicked.connect(self.stop)
        for b in (self.b_start, self.b_read, self.b_force, self.b_cancel):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.set_job(None)

    @property
    def armed(self) -> bool:
        return self._armed

    def set_job(self, detail: JobDetail | None) -> None:
        """Muestra el aviso si la oferta está recortada; cambiar de oferta deja de escuchar."""
        same = detail is not None and self.detail is not None and (
            detail.job_id == self.detail.job_id)  # fmt: skip
        self.detail = detail
        if not same or not detail.truncated:
            self.stop()
        self.setVisible(detail is not None and detail.truncated)

    def start(self) -> None:
        if self.detail is None:
            return
        if not self._armed:
            QGuiApplication.clipboard().dataChanged.connect(self.read_clipboard)
            self._armed = True
        self._show(ARMED)
        if self.detail.url and not open_url(self.detail.url):
            self._show(f"No se pudo abrir el navegador. {ARMED}")

    def stop(self) -> None:
        if self._armed:
            QGuiApplication.clipboard().dataChanged.disconnect(self.read_clipboard)
            self._armed = False
        self._rejected = ""
        self._show(IDLE)

    def read_clipboard(self) -> None:
        if not self._armed or self.detail is None:
            return
        text = QGuiApplication.clipboard().text()
        if len(text.strip()) < MIN_CLIP:
            return
        try:
            self.ctx.backend.check_completion(self.detail.job_id, text)
        except CompletionError as exc:
            self._rejected = text if exc.mismatch else ""
            self._show(f"⚠ {exc} Sigo esperando.")
            return
        self._accept(text, force=False)

    def force(self) -> None:
        if self.detail is None or not self._rejected:
            return
        try:
            self.ctx.backend.check_completion(self.detail.job_id, self._rejected, force=True)
        except CompletionError as exc:
            self._rejected = ""
            self._show(f"⚠ {exc} Sigo esperando.")
            return
        self._accept(self._rejected, force=True)

    def _accept(self, text: str, *, force: bool) -> None:
        job_id = self.detail.job_id
        self.stop()
        self._show("Texto reconocido: guardando y reanalizando…")
        self.b_start.setEnabled(False)
        actions.complete_description(self.ctx, job_id, text, force)

    def _show(self, message: str) -> None:
        self.message.setText(message)
        self.b_start.setEnabled(True)
        self.b_start.setVisible(not self._armed)
        self.b_read.setVisible(self._armed)
        self.b_cancel.setVisible(self._armed)
        self.b_force.setVisible(self._armed and bool(self._rejected))
