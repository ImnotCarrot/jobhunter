"""Arranque de la aplicación de escritorio (Qt Widgets, estilo nativo de Windows 11)."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QMessageBox

from jobhunter.config import ConfigError, Paths, get_paths, load_app_config, load_env
from jobhunter.db.migrate import current_revision, head_revision, upgrade_head
from jobhunter.db.session import make_engine, make_sessionmaker
from jobhunter.log import configure_logging, get_logger
from jobhunter.ui.backend import Backend
from jobhunter.ui.common import AppContext, Bus
from jobhunter.ui.main_window import SESSION_KEY, MainWindow
from jobhunter.ui.worker import TaskRunner

QSS = Path(__file__).with_name("style.qss")
log = get_logger("ui")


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
        (QPalette.ColorRole.Window, "#f3f4f6"), (QPalette.ColorRole.WindowText, "#1f2937"),
        (QPalette.ColorRole.Base, "#ffffff"), (QPalette.ColorRole.AlternateBase, "#fafafa"),
        (QPalette.ColorRole.Text, "#1f2937"), (QPalette.ColorRole.Button, "#ffffff"),
        (QPalette.ColorRole.ButtonText, "#374151"), (QPalette.ColorRole.Highlight, "#4f46e5"),
        (QPalette.ColorRole.HighlightedText, "#ffffff"),
        (QPalette.ColorRole.PlaceholderText, "#9ca3af"),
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


def main(argv: list[str] | None = None) -> int:
    # Debe llamarse antes de crear la QApplication.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("JobHunter")
    app.setOrganizationName("JobHunter")
    apply_style(app)

    paths = get_paths()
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
    window = MainWindow(ctx)
    window.show()
    log.info("ui started")
    return app.exec()
