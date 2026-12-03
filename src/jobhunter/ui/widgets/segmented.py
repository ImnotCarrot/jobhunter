"""Control segmentado (botones exclusivos): p. ej. «Kanban | Tabla»."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget


class SegmentedControl(QFrame):
    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("segmented")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.buttons: dict[str, QPushButton] = {}
        for key, label in options:
            b = QPushButton(label)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            self.buttons[key] = b
            lay.addWidget(b)
        self._mode = options[0][0]
        self.buttons[self._mode].setChecked(True)

    def mode(self) -> str:
        return self._mode

    def set_mode(self, key: str) -> None:
        for name, button in self.buttons.items():
            button.setChecked(name == key)
        if key != self._mode:
            self._mode = key
            self.changed.emit(key)
