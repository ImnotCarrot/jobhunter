"""Navegación lateral: botones con icono y contador."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from jobhunter.ui import theme
from jobhunter.ui.icons import icon
from jobhunter.ui.widgets.badge import Badge


class NavButton(QPushButton):
    def __init__(self, label: str, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(label, parent)
        self.setObjectName("navItem")
        self.setCheckable(True)
        self.setIconSize(QSize(18, 18))
        self.setIcon(icon(icon_name, theme.MUTED))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 10, 0)
        lay.addStretch(1)
        self.badge = Badge("", "indigo")
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge.hide()
        lay.addWidget(self.badge)
        self.toggled.connect(
            lambda on: self.setIcon(icon(icon_name, theme.PRIMARY if on else theme.MUTED)))


class NavBar(QWidget):
    currentRowChanged = Signal(int)

    def __init__(self, items: list[tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAccessibleName("Navegación")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.buttons: list[NavButton] = []
        for i, (label, icon_name) in enumerate(items):
            b = NavButton(label, icon_name)
            b.setToolTip(f"Ctrl+{i + 1}")
            b.clicked.connect(lambda _=False, i=i: self.setCurrentRow(i))
            self.group.addButton(b)
            self.buttons.append(b)
            lay.addWidget(b)
        lay.addStretch(1)
        self._row = -1

    def currentRow(self) -> int:  # noqa: N802
        return self._row

    def highlight(self, row: int) -> None:
        """Marca una sección sin navegar (p. ej. la de origen mientras se ve una ficha)."""
        self._row = row
        self.buttons[row].setChecked(True)

    def setCurrentRow(self, row: int) -> None:  # noqa: N802
        self.highlight(row)
        self.currentRowChanged.emit(row)

    def set_count(self, row: int, n: int, limit: int | None = None) -> None:
        badge = self.buttons[row].badge
        badge.setText(f"{limit}+" if limit and n >= limit else str(n))
        badge.setVisible(n > 0)
