"""Tarjeta (`QFrame#card`), sección plegable y estado vacío."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from jobhunter.ui import theme
from jobhunter.ui.icons import icon


class Card(QFrame):
    """Superficie blanca con borde. `body` es el layout del contenido; `actions` el de cabecera."""

    def __init__(self, title: str = "", parent: QWidget | None = None, padding: int = 16) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(padding, padding - 2, padding, padding)
        outer.setSpacing(10)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        self.title_label: QLabel | None = None
        if title:
            head = QHBoxLayout()
            self.title_label = QLabel(title)
            self.title_label.setObjectName("cardTitle")
            head.addWidget(self.title_label)
            head.addStretch(1)
            head.addLayout(self.actions)
            outer.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        outer.addLayout(self.body, 1)


class Collapsible(QWidget):
    def __init__(self, title: str, content: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = title
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.button = QPushButton()
        self.button.setObjectName("disclosure")
        self.button.setCheckable(True)
        self.button.toggled.connect(self._toggle)
        self.content = content
        lay.addWidget(self.button)
        lay.addWidget(content)
        self._toggle(False)

    def _toggle(self, on: bool) -> None:
        self.content.setVisible(on)
        self.button.setText(("▾  " if on else "▸  ") + self.title)


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, text: str = "",
                 parent: QWidget | None = None) -> None:  # fmt: skip
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        pic = QLabel()
        pic.setPixmap(icon(icon_name, theme.BORDER_STRONG).pixmap(48, 48))
        self.title = QLabel(title)
        self.title.setObjectName("h2")
        self.text = QLabel(text)
        self.text.setObjectName("muted")
        self.text.setWordWrap(True)
        for w in (pic, self.title, self.text):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(w)
        self.actions = QHBoxLayout()
        self.actions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addLayout(self.actions)
        lay.addStretch(1)
