"""Desglose visual de la puntuación: total grande y una barra fina por componente."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from jobhunter.ui.theme import score_tone
from jobhunter.ui.widgets.badge import Badge, repolish

COMPONENT_NAME = {"skills": "Skills", "embedding": "Similitud con tu CV", "seniority": "Seniority",
                  "location": "Ubicación", "language": "Idioma", "salary": "Salario"}  # fmt: skip


class ScoreBreakdown(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        head = QHBoxLayout()
        self.total = Badge("—", size="lg")
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        self.summary.setWordWrap(True)
        head.addWidget(self.total)
        head.addWidget(self.summary, 1)
        lay.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(5)
        self.grid.setColumnStretch(1, 1)
        lay.addLayout(self.grid)
        self.set_breakdown(None)

    def set_breakdown(self, bd: dict[str, Any] | None) -> None:
        while (item := self.grid.takeAt(0)) is not None:
            if w := item.widget():
                w.hide()
                w.deleteLater()
        if not bd:
            self.total.set("—", "neutral")
            self.summary.setText("Sin puntuación todavía.")
            return
        if bd.get("excluded"):
            self.total.set("✕", "danger")
            self.summary.setText("Descartada por el filtro duro: " + "; ".join(bd["excluded"]))
            return
        score = bd.get("score")
        self.total.set("—" if score is None else f"{score:.0f}", score_tone(score))
        # una sola frase (las barras ya detallan el resto); el resumen completo va en el tooltip
        full = bd.get("summary", "")
        skills = ((bd.get("components") or {}).get("skills") or {}).get("text")
        headline = skills or (full.splitlines() or [""])[0]
        extra = [f"× {m['factor']}: {m['reason']}" for m in bd.get("multipliers") or []]
        self.summary.setText("\n".join(filter(None, [headline, *extra])))
        self.summary.setToolTip(full)
        for row, (name, c) in enumerate((bd.get("components") or {}).items()):
            value = c.get("value")
            pct = None if value is None else round(100 * value)
            label = QLabel(COMPONENT_NAME.get(name, name))
            label.setObjectName("muted")
            bar = QProgressBar()
            bar.setObjectName("bar")
            bar.setRange(0, 100)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            bar.setValue(pct or 0)
            bar.setProperty("tone", score_tone(pct))
            bar.setAccessibleName(COMPONENT_NAME.get(name, name))
            number = QLabel("—" if pct is None else str(pct))
            number.setObjectName("muted")
            tip = f"{c.get('text', '')}\nPeso {c.get('weight', 0):.2f}"
            for col, w in enumerate((label, bar, number)):
                w.setToolTip(tip)
                self.grid.addWidget(w, row, col)
            repolish(bar)
