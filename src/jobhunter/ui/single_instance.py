"""Una sola ventana de JobHunter: si ya está abierta, el segundo arranque la trae al frente.

El cerrojo es un `QLockFile` en `data/` (si el proceso muere, Qt lo detecta y lo recupera). El
aviso viaja por un `QLocalServer`: en Windows es una tubería con nombre limitada a tu usuario, no
un puerto de red.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Qt, QThread
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QWidget

CONNECT_MS = 500
CONNECT_ATTEMPTS = 10  # la primera instancia puede estar aún arrancando
REPLY_MS = 10_000
ASFW_ANY = -1


class SingleInstance(QObject):
    def __init__(self, data_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        data_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(str(data_dir.resolve()).lower().encode("utf-8")).hexdigest()
        self.name = f"JobHunter-{digest[:16]}"
        self._lock = QLockFile(str(data_dir / "ui.lock"))
        self._lock.setStaleLockTime(0)  # una app abierta durante horas no es un cerrojo caducado
        self._server: QLocalServer | None = None
        self._activate: Callable[[], None] | None = None
        self._pending = False

    def acquire(self) -> bool:
        """True si este proceso es el único; entonces queda a la escucha de otros arranques."""
        if not self._lock.tryLock(0):
            return False
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        QLocalServer.removeServer(self.name)
        self._server.listen(self.name)
        return True

    def notify(self) -> bool:
        """Pide a la instancia abierta que se muestre. False si no contesta."""
        _allow_foreground()
        socket = QLocalSocket()
        for _ in range(CONNECT_ATTEMPTS):
            socket.connectToServer(self.name)
            if socket.waitForConnected(CONNECT_MS):
                break
            socket.abort()
            QThread.msleep(CONNECT_MS // 5)
        else:
            return False
        answered = socket.waitForReadyRead(REPLY_MS)
        socket.abort()
        return answered

    def on_activate(self, callback: Callable[[], None]) -> None:
        """Qué hacer cuando llega otro arranque (si llegó antes de tener ventana, se hace ya)."""
        self._activate = callback
        if self._pending:
            self._pending = False
            callback()

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        self._lock.unlock()

    def _on_connection(self) -> None:
        while self._server is not None and self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.disconnected.connect(socket.deleteLater)
            socket.write(b"ok")
            socket.flush()
            if self._activate is None:
                self._pending = True
            else:
                self._activate()


def bring_to_front(window: QWidget) -> None:
    """Muestra la ventana aunque esté minimizada u oculta, conservando si estaba maximizada."""
    state = window.windowState() & ~Qt.WindowState.WindowMinimized
    window.setWindowState(state | Qt.WindowState.WindowActive)
    window.show()
    window.raise_()
    window.activateWindow()
    dialog = QApplication.activeModalWidget()
    if dialog is not None:
        dialog.raise_()
        dialog.activateWindow()


def _allow_foreground() -> None:
    """Windows solo deja robar el foco si lo cede el proceso que lo tiene: este, recién lanzado."""
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
