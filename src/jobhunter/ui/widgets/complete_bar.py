"""Completar descripciones recortadas.

Al abrir la ficha de una oferta incompleta se captura sola (ver `ui/autocapture.py`). Si no se
puede o falla, se escucha el portapapeles hasta que copio un texto que contiene el comienzo de esa
oferta (o cancelo, o salgo de la ficha). El texto copiado no se guarda ni se registra si no es de
la oferta.
"""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from jobhunter.pipeline.complete import CompletionError
from jobhunter.services.tracking import JobDetail
from jobhunter.sources.manual import allows_autocapture
from jobhunter.ui import actions
from jobhunter.ui.autocapture import AutoCapture, default_desktop
from jobhunter.ui.common import AppContext, open_url

IDLE = ("Descripción recortada: la fuente solo entrega el comienzo. Vuelve a abrir la ficha para "
        "completarla.")  # fmt: skip
ARMED = ("Esperando el texto: en el navegador pulsa Ctrl+A y Ctrl+C (o selecciona solo la "
         "oferta). Se completa sola al reconocerla.")  # fmt: skip
BY_HAND = "Esta oferta no se puede completar sola: ábrela con el enlace de la cabecera."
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
        self.desktop = default_desktop()
        self.capture: AutoCapture | None = None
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
        if self.capture is not None and (not same or not detail.truncated):
            self.capture.cancel()
        self.detail = detail
        if not same or not detail.truncated:
            self.stop()
        self.setVisible(detail is not None and detail.truncated)

    def auto(self) -> None:
        """Se llama al abrir la ficha: completa la oferta si lo que hay es un recorte."""
        d = self.detail
        if d is None or not d.truncated or self.capture is not None:
            return
        if d.job_id in self._saving:
            self._show(SAVING)
        elif self._can_automate(d):
            self._capture(d)
        else:
            self._listen()
            self._show(f"{BY_HAND} {ARMED}")

    def _capture(self, d: JobDetail) -> None:
        self.stop()
        job_id = d.job_id
        self.capture = AutoCapture(
            self.desktop, self.window(), d.url, d.title,
            lambda text: self.ctx.backend.check_completion(job_id, text), open_url)  # fmt: skip
        self.capture.succeeded.connect(self._captured)
        self.capture.failed.connect(self._capture_failed)
        self.capture.start()

    def _can_automate(self, d: JobDetail) -> bool:
        # LinkedIn, Indeed, Glassdoor, InfoJobs, Jooble y Tecnoempleo: ahí copio yo a mano.
        return self.desktop is not None and bool(d.url) and allows_autocapture(d.url)

    def _captured(self, text: str) -> None:
        self._release_capture()
        self._accept(text, force=False)

    def _capture_failed(self, reason: str) -> None:
        self._release_capture()
        self._listen()  # la pestaña sigue abierta: queda la captura a mano
        self._show(f"⚠ {reason} {ARMED}")

    def _release_capture(self) -> None:
        if self.capture is not None:
            self.capture.deleteLater()
            self.capture = None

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
