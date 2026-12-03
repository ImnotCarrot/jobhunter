"""Campo de indicación multilínea con la API de `QLineEdit` (`text`/`setText`)."""

from __future__ import annotations

from PySide6.QtWidgets import QPlainTextEdit, QWidget


class HintEdit(QPlainTextEdit):
    def __init__(self, placeholder: str, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(name)
        self.setTabChangesFocus(True)
        self.setFixedHeight(76)

    def text(self) -> str:
        return " ".join(self.toPlainText().split())

    def setText(self, text: str) -> None:  # noqa: N802
        self.setPlainText(text)
