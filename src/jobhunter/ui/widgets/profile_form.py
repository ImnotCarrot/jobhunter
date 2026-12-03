"""Formulario de `config/profile.yaml` generado desde el esquema Pydantic (`ProfileConfig`).

Soporta los tipos que usa el perfil: texto, enteros (opcionales), listas de texto
(separadas por comas), listas de opciones (casillas) y listas de pares «clave: valor».
Un campo nuevo en el esquema aparece solo en el formulario.
"""

from __future__ import annotations

import types
from collections.abc import Callable
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from jobhunter.ui.widgets.card import Card

LABELS = {
    "candidate": "Datos personales", "search": "Búsqueda", "full_name": "Nombre completo",
    "email": "Email", "phone": "Teléfono", "location": "Ciudad", "links": "Enlaces",
    "github": "GitHub", "linkedin": "LinkedIn", "portfolio": "Portfolio",
    "languages": "Idiomas (uno por línea: «idioma: nivel»)",
    "availability": "Disponibilidad (la puede citar la carta)",
    "roles_include": "Puestos que busco", "roles_exclude_title": "Excluir si el título contiene",
    "seniority_target": "Seniority objetivo", "max_years_required": "Máx. años exigidos",
    "work_modes_ok": "Modalidades aceptadas", "locations": "Ubicaciones",
    "remote_countries": "Países válidos para remoto", "onsite_cities": "Ciudades presenciales/híbridas",
    "languages_ok": "Idiomas de oferta aceptados",
    "stack_preferred": "Stack preferido", "stack_avoid": "Stack a evitar",
}  # fmt: skip

Getter = Callable[[], Any]
Setter = Callable[[Any], None]


def _unwrap_optional(tp: Any) -> tuple[Any, bool]:
    if get_origin(tp) in (Union, types.UnionType):
        args = [a for a in get_args(tp) if a is not type(None)]
        if len(args) == 1:
            return args[0], len(args) != len(get_args(tp))
    return tp, False


def _label(name: str) -> str:
    return LABELS.get(name, name.replace("_", " ").capitalize())


class ProfileForm(QWidget):
    def __init__(self, model: type[BaseModel], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model = model
        self._get: Getter
        self._set: Setter
        root = QWidget()
        box, self._get, self._set = self._build_model(model)
        lay = QVBoxLayout(root)
        lay.addWidget(box)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(root)
        scroll.setAccessibleName("Formulario del perfil")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

    # ------------------------------------------------------------------ API
    def set_data(self, data: dict[str, Any]) -> None:
        self._set(data)

    def get_data(self) -> dict[str, Any]:
        return self._get()

    # ------------------------------------------------------------------ construcción
    def _build_model(self, cls: type[BaseModel],
                     title: str | None = None) -> tuple[QWidget, Getter, Setter]:  # fmt: skip
        """Sin `title` es la raíz (tarjetas apiladas); con él, una tarjeta con su formulario."""
        top = title is None
        container: QWidget
        lay: Any
        if top:
            container = QWidget()
            lay = QVBoxLayout(container)
        else:
            container = Card(title, padding=14)
            lay = QFormLayout()
            container.body.addLayout(lay)
        fields: dict[str, tuple[Getter, Setter]] = {}
        for name, info in cls.model_fields.items():
            tp, _optional = _unwrap_optional(info.annotation)
            widget, g, s = self._build_field(name, tp)
            if isinstance(widget, Card):
                lay.addWidget(widget) if top else lay.addRow(widget)
            else:
                if isinstance(lay, QFormLayout):
                    lay.addRow(_label(name) + ":", widget)
                else:
                    sub = Card(_label(name), padding=14)
                    sub.body.addWidget(widget)
                    lay.addWidget(sub)
            fields[name] = (g, s)

        def get() -> dict[str, Any]:
            return {n: g() for n, (g, _) in fields.items()}

        def set_(data: dict[str, Any]) -> None:
            data = data or {}
            for n, (_, s) in fields.items():
                if n in data:
                    s(data[n])

        return container, get, set_

    def _build_field(self, name: str, tp: Any) -> tuple[QWidget, Getter, Setter]:
        origin = get_origin(tp)
        if isinstance(tp, type) and issubclass(tp, BaseModel):
            return self._build_model(tp, _label(name))
        if origin is list:
            (item,) = get_args(tp)
            item, _ = _unwrap_optional(item)
            if get_origin(item) is Literal:
                return self._build_choices(name, list(get_args(item)))
            if isinstance(item, type) and issubclass(item, BaseModel):
                return self._build_pairs(name, item)
            return self._build_csv(name)
        if tp is int:
            return self._build_int(name)
        return self._build_text(name)

    def _build_text(self, name: str) -> tuple[QWidget, Getter, Setter]:
        w = QLineEdit()
        w.setAccessibleName(_label(name))
        return w, lambda: w.text().strip(), lambda v: w.setText("" if v is None else str(v))

    def _build_int(self, name: str) -> tuple[QWidget, Getter, Setter]:
        w = QLineEdit()
        w.setAccessibleName(_label(name))
        w.setPlaceholderText("vacío = sin valor")

        def get() -> Any:
            t = w.text().strip()
            return int(t) if t.lstrip("-").isdigit() else (t or None)

        return w, get, lambda v: w.setText("" if v is None else str(v))

    def _build_csv(self, name: str) -> tuple[QWidget, Getter, Setter]:
        w = QLineEdit()
        w.setAccessibleName(_label(name))
        w.setPlaceholderText("valores separados por comas")

        def get() -> list[str]:
            return [x.strip() for x in w.text().split(",") if x.strip()]

        return w, get, lambda v: w.setText(", ".join(str(x) for x in (v or [])))

    def _build_choices(self, name: str, options: list[str]) -> tuple[QWidget, Getter, Setter]:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        boxes = {o: QCheckBox(o) for o in options}
        for o, b in boxes.items():
            b.setAccessibleName(f"{_label(name)}: {o}")
            lay.addWidget(b)
        lay.addStretch(1)

        def set_(v: Any) -> None:
            chosen = set(v or [])
            for o, b in boxes.items():
                b.setChecked(o in chosen)

        return w, lambda: [o for o, b in boxes.items() if b.isChecked()], set_

    def _build_pairs(self, name: str, item: type[BaseModel]) -> tuple[QWidget, Getter, Setter]:
        keys = list(item.model_fields)
        w = QPlainTextEdit()
        w.setAccessibleName(_label(name))
        w.setFixedHeight(80)
        w.setPlaceholderText(": ".join(keys))

        def get() -> list[dict[str, str]]:
            out = []
            for line in w.toPlainText().splitlines():
                if not line.strip():
                    continue
                parts = [p.strip() for p in line.split(":", len(keys) - 1)]
                parts += [""] * (len(keys) - len(parts))
                out.append(dict(zip(keys, parts, strict=False)))
            return out

        def set_(v: Any) -> None:
            w.setPlainText("\n".join(": ".join(str(d.get(k, "")) for k in keys) for d in (v or [])))

        return w, get, set_

