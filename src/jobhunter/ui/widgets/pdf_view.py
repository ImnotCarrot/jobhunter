"""Visor PDF nativo (QPdfView). Carga desde memoria: así Windows no bloquea el fichero y
el CV/carta se pueden regenerar mientras se visualizan."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import QLabel, QStackedLayout, QWidget


class PdfPanel(QWidget):
    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.doc = QPdfDocument(self)
        self.view = QPdfView(self)
        self.view.setDocument(self.doc)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.view.setAccessibleName(name)
        self.view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.empty = QLabel("Sin documento todavía.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setObjectName("empty")
        lay = QStackedLayout(self)
        lay.addWidget(self.empty)
        lay.addWidget(self.view)
        self._lay = lay
        self._buf: QBuffer | None = None
        self.path: Path | None = None

    def clear(self, message: str = "Sin documento todavía.") -> None:
        self.doc.close()
        self._buf = None
        self.path = None
        self.empty.setText(message)
        self._lay.setCurrentWidget(self.empty)

    def load(self, path: Path | None) -> bool:
        if path is None or not path.is_file():
            self.clear()
            return False
        data = QByteArray(path.read_bytes())
        self.doc.close()
        buf = QBuffer(self)
        buf.setData(data)
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        self._buf = buf  # el documento lee del buffer mientras esté abierto
        self.doc.load(buf)
        err = self.doc.error()
        if err != QPdfDocument.Error.None_:
            self.clear(f"No se pudo abrir el PDF ({err.name}).")
            return False
        self.path = path
        self._lay.setCurrentWidget(self.view)
        return True

    @property
    def page_count(self) -> int:
        return self.doc.pageCount()
