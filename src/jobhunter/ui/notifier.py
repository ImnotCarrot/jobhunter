"""Resumen diario como notificación nativa de Windows (icono de la bandeja del sistema).

`QSystemTrayIcon.showMessage` usa el sistema de notificaciones de Windows 11 sin registrar
nada ni añadir dependencias. Al pulsar el aviso se abre la app en la mejor oferta.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time, timedelta

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from jobhunter.db.base import utcnow
from jobhunter.services.digest import Digest
from jobhunter.ui.common import AppContext

LAST_DIGEST_KEY = "digest/last"  # ISO UTC del último resumen mostrado
CHECK_EVERY_MS = 60_000


def parse_hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def digest_due(now_local: datetime, at: time, last_shown: datetime | None) -> bool:
    """True si ya pasó la hora de hoy y todavía no se mostró el resumen de hoy."""
    if now_local.time() < at:
        return False
    return last_shown is None or last_shown.astimezone().date() < now_local.date()


class Notifier(QObject):
    def __init__(
        self,
        ctx: AppContext,
        *,
        open_job: Callable[[int | None], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._open_job = open_job
        self._top_job: int | None = None
        self.tray: QSystemTrayIcon | None = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)

    # ------------------------------------------------------------------ arranque
    @property
    def cfg(self):  # noqa: ANN201
        return self.ctx.backend.app_cfg.notifications

    def available(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def start(self) -> bool:
        """Crea el icono de la bandeja y el temporizador. False si no está activado/disponible."""
        if not self.cfg.daily_digest or not self.available():
            return False
        app = QApplication.instance()
        icon = app.windowIcon() if app and not app.windowIcon().isNull() else QIcon(
            app.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)
            if app else QIcon()
        )
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("JobHunter")
        menu = QMenu()
        act_open = QAction("Abrir JobHunter", menu)
        act_open.triggered.connect(lambda: self._open_job(None))
        act_now = QAction("Mostrar resumen ahora", menu)
        act_now.triggered.connect(lambda: self.show_digest(force=True))
        menu.addAction(act_open)
        menu.addAction(act_now)
        self.tray.setContextMenu(menu)
        self._menu = menu
        self.tray.messageClicked.connect(lambda: self._open_job(self._top_job))
        self.tray.activated.connect(self._on_activated)
        self.tray.show()
        self.timer.start(CHECK_EVERY_MS)
        self.check()
        return True

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._open_job(None)

    # ------------------------------------------------------------------ lógica
    def last_shown(self) -> datetime | None:
        raw = self.ctx.settings.value(LAST_DIGEST_KEY)
        try:
            return datetime.fromisoformat(str(raw)) if raw else None
        except ValueError:
            return None

    def check(self, now: datetime | None = None) -> bool:
        now_local = now or datetime.now().astimezone()
        if digest_due(now_local, parse_hhmm(self.cfg.time), self.last_shown()):
            return self.show_digest()
        return False

    def show_digest(self, *, force: bool = False) -> bool:
        """Calcula el resumen y lo muestra. Sin novedades solo se avisa si se pidió a mano."""
        be = self.ctx.backend
        last = self.last_shown()
        since = last if last and utcnow() - last < timedelta(days=3) else None
        digest: Digest = be.digest(since)
        self.ctx.settings.setValue(LAST_DIGEST_KEY, utcnow().isoformat())
        self.ctx.settings.sync()
        if digest.is_empty and not force:
            return False
        self._top_job = digest.top_job_id
        if self.tray is not None:
            self.tray.showMessage(
                digest.title if not digest.is_empty else "JobHunter",
                digest.message,
                QSystemTrayIcon.MessageIcon.Information,
                15_000,
            )
        return True
