"""Arranque de la aplicación de escritorio (Qt Widgets, estilo nativo de Windows 11)."""

from __future__ import annotations

import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QMessageBox

from jobhunter.config import ConfigError, Paths, get_paths, load_app_config, load_env
from jobhunter.db.migrate import current_revision, head_revision, upgrade_head
from jobhunter.db.session import make_engine, make_sessionmaker
from jobhunter.log import configure_logging, get_logger
from jobhunter.ui.backend import Backend
from jobhunter.ui.common import AppContext, Bus
from jobhunter.ui.icons import make_app_icon
from jobhunter.ui.main_window import SESSION_KEY, MainWindow
from jobhunter.ui.single_instance import SingleInstance, bring_to_front
from jobhunter.ui.worker import TaskRunner

QSS = Path(__file__).with_name("style.qss")
log = get_logger("ui")


APP_ID = "JobHunter.Desktop"


def set_windows_app_id() -> None:
    """Identidad propia en la barra de tareas (si no, Windows agrupa la ventana bajo python.exe)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError):
        pass


def high_contrast() -> bool:
    """True si Windows está en alto contraste: se usa la paleta del sistema sin hoja de estilos."""
    try:
        hints = QGuiApplication.styleHints()
        pref = hints.accessibility().contrastPreference()
        return pref == Qt.ContrastPreference.HighContrast
    except AttributeError:  # Qt < 6.10
        return False


def apply_style(app: QApplication) -> None:
    from PySide6.QtWidgets import QStyleFactory

    if high_contrast():
        styles = [k.lower() for k in QStyleFactory.keys()]  # noqa: SIM118  (lista de Qt)
        if "windows11" in styles:
            app.setStyle("windows11")
        return
    # Fusion + paleta clara fija: la hoja de estilos se ve igual con el tema claro u oscuro de Windows.
    app.setStyle("Fusion")
    pal = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, "#F8FAFC"), (QPalette.ColorRole.WindowText, "#334155"),
        (QPalette.ColorRole.Base, "#ffffff"), (QPalette.ColorRole.AlternateBase, "#FBFDFF"),
        (QPalette.ColorRole.Text, "#334155"), (QPalette.ColorRole.Button, "#ffffff"),
        (QPalette.ColorRole.ButtonText, "#334155"), (QPalette.ColorRole.Highlight, "#4F46E5"),
        (QPalette.ColorRole.HighlightedText, "#ffffff"),
        (QPalette.ColorRole.PlaceholderText, "#94A3B8"),
    ):  # fmt: skip
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    if QSS.is_file():
        app.setStyleSheet(QSS.read_text(encoding="utf-8"))


def read_last_session(settings: QSettings) -> datetime | None:
    raw = settings.value(SESSION_KEY)
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def ensure_database(paths: Paths) -> bool:
    """Si la BD no está en la última migración, ofrece aplicarla. False = no se puede seguir."""
    head = head_revision(paths.root)
    if current_revision(paths.db_url) == head:
        return True
    r = QMessageBox.question(
        None, "Base de datos",
        "La base de datos no está actualizada. ¿Aplicar las migraciones ahora?",
    )  # fmt: skip
    if r != QMessageBox.StandardButton.Yes:
        return False
    upgrade_head(paths.db_url, paths.root)
    return True


def build_context(paths: Paths, app_cfg=None, *, sf=None) -> AppContext:  # noqa: ANN001
    app_cfg = app_cfg or load_app_config(paths.app_yaml)
    sf = sf or make_sessionmaker(make_engine(paths.db_url))
    settings = QSettings(str(paths.data_dir / "ui.ini"), QSettings.Format.IniFormat)
    ctx = AppContext(Backend(sf, app_cfg, paths), TaskRunner(), settings, Bus())
    ctx.last_session = read_last_session(settings)
    return ctx


DIGEST_LINGER_MS = 30_000


def run_digest_only(app: QApplication, ctx: AppContext, instance: SingleInstance) -> int:
    """`--digest` (tarea programada): muestra el aviso desde la bandeja y se cierra.

    Si pulsas el aviso se abre la ventana y la app sigue; si no, termina a los 30 s.
    """
    from jobhunter.ui.notifier import Notifier

    app.setQuitOnLastWindowClosed(False)
    window = MainWindow(ctx)

    def open_job(job_id: int | None) -> None:
        bring_to_front(window)
        if job_id is not None:
            window.show_job(job_id)
        app.setQuitOnLastWindowClosed(True)

    instance.on_activate(lambda: open_job(None))
    notifier = Notifier(ctx, open_job=open_job)
    if not notifier.start():  # desactivado en la config o sin bandeja
        return 0
    QTimer.singleShot(DIGEST_LINGER_MS, lambda: None if window.isVisible() else app.quit())
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    # Debe llamarse antes de crear la QApplication.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    set_windows_app_id()
    app = QApplication(argv if argv is not None else sys.argv)
    app.setWindowIcon(make_app_icon())
    app.setApplicationName("JobHunter")
    app.setOrganizationName("JobHunter")
    apply_style(app)

    paths = get_paths()
    digest_only = "--digest" in (argv if argv is not None else sys.argv)[1:]
    instance = SingleInstance(paths.data_dir)
    if not instance.acquire():
        # Ya hay una instancia: ella misma avisa del resumen; un arranque normal la trae al frente.
        if not digest_only and not instance.notify():
            QMessageBox.warning(
                None, "JobHunter", "JobHunter ya está abierto, pero no responde."
            )
        return 0
    configure_logging(load_env(paths.root).log_level, log_dir=paths.log_dir,
                      console_level="WARNING")  # fmt: skip
    try:
        app_cfg = load_app_config(paths.app_yaml)
    except ConfigError as exc:
        QMessageBox.critical(None, "Configuración no válida", str(exc))
        return 1
    if not ensure_database(paths):
        return 1
    ctx = build_context(paths, app_cfg)
    try:  # barato; un fallo aquí no debe impedir abrir la app
        ctx.backend.housekeeping()
    except Exception as exc:  # noqa: BLE001
        log.warning("housekeeping failed", error=type(exc).__name__)
    if digest_only:
        return run_digest_only(app, ctx, instance)
    window = MainWindow(ctx)
    window.show()
    from jobhunter.ui.notifier import Notifier

    def open_job(job_id: int | None) -> None:
        bring_to_front(window)
        if job_id is not None:
            window.show_job(job_id)

    instance.on_activate(lambda: open_job(None))
    window.notifier = Notifier(ctx, open_job=open_job, parent=window)
    window.notifier.start()
    log.info("ui started")
    code = app.exec()
    if ctx.runner.busy:
        # Hay una tarea que no se puede interrumpir: salir ya en vez de esperar a que acabe.
        logging.shutdown()
        os._exit(code)
    return code
