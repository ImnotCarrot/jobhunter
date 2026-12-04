"""Captura de una oferta con un clic: abre, copia, comprueba, cierra la pestaña y vuelve.

Usa mi navegador de siempre y las mismas teclas que pulsaría yo (Ctrl+A, Ctrl+C, Ctrl+W), una
oferta por clic. Mientras tanto una captura fija de la pantalla tapa el navegador. Ctrl+W solo se
envía si lo copiado de la ventana activa se ha reconocido como esa oferta.
"""

from __future__ import annotations

import re
import sys
import time
from collections.abc import Callable
from typing import Protocol

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap, QScreen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from jobhunter.pipeline.complete import CompletionError

BROWSERS = ("brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe")
TICK_MS = 100
SETTLE_S = 1.5  # desde que la pestaña tiene un título reconocible hasta el primer Ctrl+A
COPY_S = 0.4  # margen para que el navegador escriba en el portapapeles
RETRY_S = 1.2
TIMEOUT_S = 20.0


class Desktop(Protocol):
    def foreground(self) -> tuple[int, str, str]:
        """(ventana activa, título, ejecutable en minúsculas)."""

    def send_ctrl(self, key: str) -> None: ...

    def focus(self, hwnd: int) -> None: ...

    def allow_foreground(self) -> None: ...


def title_matches(window_title: str, job_title: str) -> bool:
    """La pestaña activa parece la de la oferta (o la de Adzuna mientras carga)."""
    shown = window_title.casefold()
    words = [w for w in re.findall(r"\w+", job_title.casefold()) if len(w) >= 4]
    return "adzuna" in shown or any(w in shown for w in words)


class Cover(QWidget):
    """Foto de una pantalla fijada encima de todo; no coge el foco, así las teclas van debajo."""

    cancelled = Signal()

    def __init__(self, screen: QScreen) -> None:
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)  # fmt: skip
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.shot: QPixmap = screen.grabWindow(0)  # solo en memoria
        self.setGeometry(screen.geometry())
        # Ventana «layered»: Chromium no la considera oclusión y sigue pintando la página debajo.
        self.setWindowOpacity(0.999)
        box = QWidget()
        box.setObjectName("card")
        box.setAutoFillBackground(True)
        row = QHBoxLayout(box)
        row.addWidget(QLabel("Completando la oferta…"))
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.cancelled)
        row.addWidget(cancel)
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        lay.addWidget(box, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(80)

    def paintEvent(self, event: object) -> None:  # noqa: N802
        QPainter(self).drawPixmap(self.rect(), self.shot)


class AutoCapture(QObject):
    """Una captura. Avanza con un temporizador, sin bloquear la interfaz."""

    succeeded = Signal(str)  # texto copiado, ya comprobado
    failed = Signal(str)  # motivo; la pestaña queda abierta

    def __init__(
        self,
        desktop: Desktop,
        window: QWidget,
        url: str,
        job_title: str,
        check: Callable[[str], object],
        opener: Callable[[str], bool],
        *,
        clock: Callable[[], float] = time.monotonic,
        cover: bool = True,
    ) -> None:
        super().__init__(window)
        self.desktop, self.window, self.url, self.job_title = desktop, window, url, job_title
        self.check, self.opener, self.clock, self.use_cover = check, opener, clock, cover
        self.covers: list[Cover] = []
        self.running = False
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._saved = ""
        self._deadline = 0.0
        self._next = 0.0
        self._browser = 0  # ventana del navegador, en cuanto tiene delante la oferta
        self._copying = False
        self._reason = ""

    def start(self) -> None:
        self.running = True
        self._saved = QGuiApplication.clipboard().text()
        self._deadline = self.clock() + TIMEOUT_S
        if self.use_cover:
            for screen in QGuiApplication.screens():
                cover = Cover(screen)
                cover.cancelled.connect(self.cancel)
                cover.show()
                self.covers.append(cover)
        self.desktop.allow_foreground()
        if not self.opener(self.url):
            self._fail("No se pudo abrir el navegador.")
            return
        self._timer.start()

    def cancel(self) -> None:
        if self.running:
            self._fail("Captura cancelada.")

    def tick(self) -> None:
        if not self.running:
            return
        now = self.clock()
        if now > self._deadline:
            self._fail(self._reason or "El navegador no ha mostrado la oferta a tiempo.")
            return
        hwnd, title, exe = self.desktop.foreground()
        if not self._browser:
            if exe in BROWSERS and title_matches(title, self.job_title):
                self._browser = hwnd
                self._next = now + SETTLE_S
            return
        if hwnd != self._browser:
            self._fail("Has cambiado de ventana: no envío más teclas.")
            return
        if now < self._next:
            return
        clipboard = QGuiApplication.clipboard()
        if not self._copying:
            clipboard.clear()
            self.desktop.send_ctrl("A")
            self.desktop.send_ctrl("C")
            self._copying, self._next = True, now + COPY_S
            return
        self._copying, self._next = False, now + RETRY_S
        text = clipboard.text()
        if not text.strip():
            self._reason = "La página no ha dejado copiar texto."
            return
        try:
            self.check(text)
        except CompletionError as exc:
            self._reason = str(exc)
            return
        self.desktop.send_ctrl("W")
        self._finish()
        self.desktop.focus(int(self.window.winId()))
        self.succeeded.emit(text)

    def _fail(self, reason: str) -> None:
        self._finish()
        self.failed.emit(reason)

    def _finish(self) -> None:
        self.running = False
        self._timer.stop()
        clipboard = QGuiApplication.clipboard()
        if self._saved:
            clipboard.setText(self._saved)
        else:
            clipboard.clear()
        for cover in self.covers:
            cover.close()
            cover.deleteLater()
        self.covers.clear()


def default_desktop() -> Desktop | None:
    if sys.platform != "win32":
        return None
    from jobhunter.ui.win_desktop import WindowsDesktop

    return WindowsDesktop()
