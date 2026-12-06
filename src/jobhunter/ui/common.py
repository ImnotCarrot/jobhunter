"""Piezas compartidas por las vistas: contexto, formato y widgets pequeños."""

from __future__ import annotations

import html
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QMessageBox,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from jobhunter.pipeline.junior_filter import LABELS
from jobhunter.services.tracking import STATE_LABELS, STATES
from jobhunter.ui.backend import Backend
from jobhunter.ui.widgets.badge import paint_pill
from jobhunter.ui.worker import TaskRunner

STATE_CHOICES: list[tuple[str, str]] = [(s.value, STATE_LABELS[s]) for s in STATES]
STATE_NAME = dict(STATE_CHOICES)
# «Vista» es solo una marca de la Bandeja: no es una columna ni un destino de candidatura.
BOARD_CHOICES = [(v, label) for v, label in STATE_CHOICES if v != "viewed"]
SENIORITY_NAME = {k.value: v for k, v in LABELS.items()}
REMOTE_NAME = {"remote": "Remoto", "hybrid": "Híbrido", "onsite": "Presencial",
               "unknown": "Sin dato"}  # fmt: skip
FEEDBACK_NAME = {"like": "👍", "dislike": "👎", None: ""}
SEVERITY_NAME = {"error": "Error", "warning": "Aviso"}


class Bus(QObject):
    """Eventos globales entre vistas (navegación y datos que cambian)."""

    openJob = Signal(int)
    openDocuments = Signal(int)
    jobsChanged = Signal()  # nuevas ofertas, puntuaciones, estados
    documentsChanged = Signal(int)  # job_id
    configChanged = Signal()
    message = Signal(str, int)  # texto, ms en la barra de estado


@dataclass
class AppContext:
    backend: Backend
    runner: TaskRunner
    settings: QSettings
    bus: Bus
    last_session: datetime | None = None

    def run(self, name: str, fn: Any, *, on_done: Any = None, on_error: Any = None) -> None:
        """Encola una tarea pesada; los errores se muestran en un diálogo si no hay manejador."""

        def default_error(err: str) -> None:
            self.bus.message.emit(f"✗ {name}: {err}", 8000)

        self.runner.submit(name, fn, on_done=on_done, on_error=on_error or default_error)


# --------------------------------------------------------------------------- formato


def fmt_dt(dt: datetime | None, with_time: bool = True) -> str:
    if dt is None:
        return "—"
    local = dt.astimezone() if dt.tzinfo else dt
    return local.strftime("%d/%m/%Y %H:%M" if with_time else "%d/%m/%Y")


def esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""))


def open_path(path: Path | str) -> bool:
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def open_url(url: str) -> bool:
    return QDesktopServices.openUrl(QUrl(url))


def error_box(parent: QWidget | None, title: str, text: str) -> None:
    QMessageBox.warning(parent, title, text)


def heading(text: str, level: int = 1) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("h1" if level == 1 else "h2")
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lab.setWordWrap(True)
    return lab


def debounce(parent: QObject, ms: int, fn: Any) -> QTimer:
    t = QTimer(parent)
    t.setSingleShot(True)
    t.setInterval(ms)
    t.timeout.connect(fn)
    return t


class SeverityDelegate(QStyledItemDelegate):
    def paint(self, painter: Any, option: Any, index: Any) -> None:
        sev = index.data(Qt.ItemDataRole.UserRole)
        tone = "danger" if sev == "error" else "warning"
        rect = option.rect
        paint_pill(painter, rect.left() + 6, rect.center().y() + 1,
                   str(index.data(Qt.ItemDataRole.DisplayRole)), tone, option.font)  # fmt: skip


class ViolationList(QTreeWidget):
    """Informe de validación: gravedad, regla, motivo y frase."""

    def __init__(self, parent: QWidget | None = None, *, compact: bool = False) -> None:
        super().__init__(parent)
        self.setColumnCount(4)
        self.setHeaderLabels(["Gravedad", "Regla", "Motivo", "Texto"])
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        self.setAccessibleName("Informe de validación")
        h = self.header()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.setItemDelegateForColumn(0, SeverityDelegate(self))
        if compact:  # regla y texto quedan en el detalle de la fila seleccionada
            self.setColumnHidden(1, True)
            self.setColumnHidden(3, True)

    def set_violations(self, items: Iterable[Any]) -> int:
        """Acepta `Violation` o dicts (de report.json). Devuelve el número de filas."""
        self.clear()
        n = 0
        for v in items:
            d = v if isinstance(v, dict) else v.__dict__
            sev = d.get("severity", "error")
            row = QTreeWidgetItem([SEVERITY_NAME.get(sev, sev), d.get("rule", ""),
                                   d.get("reason", ""), d.get("text", "")])  # fmt: skip
            row.setData(0, Qt.ItemDataRole.UserRole, sev)
            for col in range(4):
                row.setToolTip(col, f"[{row.text(1)}] {row.text(2)}\n{row.text(3)}")
            if sev == "error":
                row.setForeground(0, self.palette().brush(self.foregroundRole()))
                font = row.font(0)
                font.setBold(True)
                row.setFont(0, font)
            self.addTopLevelItem(row)
            n += 1
        return n

    def severities(self) -> list[str]:
        return [self.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                for i in range(self.topLevelItemCount())]  # fmt: skip


def report_violations(report: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not report:
        return []
    val = report.get("validation") or {}
    return [*val.get("errors", []), *val.get("warnings", [])]
