"""Completar descripciones recortadas.

Al abrir la ficha de una oferta incompleta se escucha el portapapeles hasta que copio un texto
que contiene el comienzo de esa oferta (o cancelo, o salgo de la ficha). La app no abre ni copia
nada por su cuenta. El texto copiado no se guarda ni se registra si no es de la oferta.
"""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from jobhunter.pipeline.complete import CompletionError
from jobhunter.services.tracking import JobDetail
from jobhunter.ui import actions
from jobhunter.ui.common import AppContext

IDLE = ("Descripción recortada: la fuente solo entrega el comienzo. Vuelve a abrir la ficha para "
        "completarla.")  # fmt: skip
ARMED = ("Esperando el texto: en el navegador pulsa Ctrl+A y Ctrl+C (o selecciona solo la "
         "oferta). Se completa sola al reconocerla.")  # fmt: skip
OPEN = "Ábrela con el enlace de la cabecera."
SAVING = "Texto reconocido: guardando y reanalizando…"
MIN_CLIP = 100  # copias más cortas (una palabra, un enlace) se ignoran sin avisar


class CompleteBar(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.detail: JobDetail | None = None
        self._armed = False
        self._rejected = ""
        self._saving: set[int] = set()  # capturadas y aún en la cola de trabajo
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setObjectName("muted")
        lay.addWidget(self.message)
        row = QHBoxLayout()
        self.b_read = QPushButton("Leer portapapeles")
        self.b_force = QPushButton("Usar el texto igualmente")
        self.b_cancel = QPushButton("Cancelar")
        self.b_cancel.setObjectName("ghost")
        self.b_read.clicked.connect(self.read_clipboard)
        self.b_force.clicked.connect(self.force)
        self.b_cancel.clicked.connect(self.stop)
        for b in (self.b_read, self.b_force, self.b_cancel):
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

    def auto(self) -> None:
        """Se llama al abrir la ficha: si la oferta está recortada, espera a que la copie."""
        d = self.detail
        if d is None or not d.truncated:
            return
        if d.job_id in self._saving:
            self._show(SAVING)
        else:
            self._listen()
            self._show(f"{OPEN} {ARMED}")

    def _listen(self) -> None:
        if not self._armed:
            QGuiApplication.clipboard().dataChanged.connect(self.read_clipboard)
            self._armed = True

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
        self._show(SAVING)
        self._saving.add(job_id)
        actions.complete_description(self.ctx, job_id, text, force,
                                     on_finish=lambda: self._saving.discard(job_id))  # fmt: skip

    def _show(self, message: str) -> None:
        self.message.setText(message)
        self.b_read.setVisible(self._armed)
        self.b_cancel.setVisible(self._armed)
        self.b_force.setVisible(self._armed and bool(self._rejected))
