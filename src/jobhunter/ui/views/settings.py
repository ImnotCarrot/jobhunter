"""Ajustes: diagnóstico (`doctor`), modelo activo y editor del perfil."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from jobhunter.config import ConfigError, ProfileConfig
from jobhunter.ui.common import AppContext, debounce, error_box, heading
from jobhunter.ui.widgets.badge import Badge
from jobhunter.ui.widgets.card import Card, EmptyState
from jobhunter.ui.widgets.pill_delegate import TONE_ROLE, PillDelegate
from jobhunter.ui.widgets.profile_form import ProfileForm

STATUS_TEXT = {"ok": "Correcto", "warn": "Aviso", "fail": "Error", "skip": "Omitido"}
STATUS_TONE = {"ok": "success", "warn": "warning", "fail": "danger", "skip": "neutral"}


class SettingsView(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)
        lay.addWidget(heading("Ajustes y diagnóstico"))
        self.tabs = QTabWidget()
        self.tabs.setObjectName("pageTabs")
        lay.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_doctor(), "Diagnóstico y modelo")
        self.tabs.addTab(self._build_profile(), "Perfil de búsqueda")
        self.tabs.addTab(self._build_weights(), "Pesos del ranking")

    # ------------------------------------------------------------------ doctor + modelo
    @staticmethod
    def _page() -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 12, 0, 0)
        v.setSpacing(12)
        return w, v

    def _build_doctor(self) -> QWidget:
        w, v = self._page()
        v.addWidget(self._build_model_card())
        card = Card("Diagnóstico del sistema")
        self.doctor_status = QLabel("Sin comprobar todavía.")
        self.doctor_status.setObjectName("muted")
        self.doctor_status.setWordWrap(True)
        self.b_doctor = QPushButton("Volver a comprobar")
        self.b_doctor.clicked.connect(self.run_doctor)
        card.actions.addWidget(self.b_doctor)
        card.body.addWidget(self.doctor_status)
        self.doctor_pages = QStackedWidget()
        self.doctor_empty = EmptyState(
            "settings", "Aún no se ha comprobado el sistema",
            "Revisa Python, la configuración, Ollama, los modelos, la GPU, Chromium y la base "
            "de datos. La prueba de GPU carga el modelo, por eso no se lanza sola.")  # fmt: skip
        self.b_first_check = QPushButton("Comprobar ahora")
        self.b_first_check.setObjectName("primary")
        self.b_first_check.clicked.connect(self.run_doctor)
        self.doctor_empty.actions.addWidget(self.b_first_check)
        self.doctor_pages.addWidget(self.doctor_empty)
        self.doctor = QTableWidget(0, 4)
        self.doctor.setHorizontalHeaderLabels(["Comprobación", "Resultado", "Detalle", "Qué hacer"])
        self.doctor.setAccessibleName("Resultado del diagnóstico")
        self.doctor.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.doctor.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.doctor.setItemDelegate(PillDelegate(self.doctor))
        self.doctor.setShowGrid(False)
        self.doctor.setWordWrap(True)
        self.doctor.verticalHeader().setVisible(False)
        h = self.doctor.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.doctor_pages.addWidget(self.doctor)
        card.body.addWidget(self.doctor_pages, 1)
        v.addWidget(card, 1)
        return w

    def _build_model_card(self) -> Card:
        card = Card("Modelo de generación (Ollama)")
        self.conn = Badge("Sin comprobar")
        self.conn.setAccessibleName("Estado de la conexión con Ollama")
        card.actions.addWidget(self.conn)
        row = QHBoxLayout()
        self.model_combo = QComboBox()
        self.model_combo.setAccessibleName("Modelo de generación")
        self.model_combo.setEditable(False)
        self.model_combo.setMinimumWidth(280)
        self.b_models = QPushButton("Cargar modelos")
        self.b_models.clicked.connect(self.load_models)
        self.b_use_model = QPushButton("Aplicar modelo")
        self.b_use_model.setObjectName("primary")
        self.b_use_model.clicked.connect(self.use_model)
        row.addWidget(self.model_combo, 1)
        row.addWidget(self.b_models)
        row.addWidget(self.b_use_model)
        card.body.addLayout(row)
        self.model_label = QLabel()
        self.model_label.setObjectName("muted")
        self.model_label.setWordWrap(True)
        card.body.addWidget(self.model_label)
        self._show_current_model()
        return card

    def _show_current_model(self) -> None:
        cur = self.ctx.backend.app_cfg.llm.generation_model or "(sin configurar)"
        self.model_label.setText(f"Actual: {cur}")
        if self.model_combo.findText(cur) < 0 and cur != "(sin configurar)":
            self.model_combo.addItem(cur)
        self.model_combo.setCurrentIndex(max(self.model_combo.findText(cur), 0))

    def run_doctor(self) -> None:
        be = self.ctx.backend
        self.b_doctor.setEnabled(False)
        self.b_first_check.setEnabled(False)
        self.doctor_status.setText("Comprobando…")

        def done(results: list[Any]) -> None:
            self.b_doctor.setEnabled(True)
            self.b_first_check.setEnabled(True)
            self.doctor_pages.setCurrentWidget(self.doctor)
            self.doctor.setUpdatesEnabled(False)
            self.doctor.setRowCount(len(results))
            for i, r in enumerate(results):
                vals = [r.name, STATUS_TEXT.get(r.status.value, r.status.value), r.detail, r.fix]
                for j, val in enumerate(vals):
                    item = QTableWidgetItem(val)
                    item.setToolTip(val)
                    self.doctor.setItem(i, j, item)
                self.doctor.item(i, 1).setData(TONE_ROLE, STATUS_TONE.get(r.status.value, "neutral"))
            self.doctor.resizeColumnToContents(0)
            self.doctor.resizeColumnToContents(1)
            self.doctor.resizeRowsToContents()
            self.doctor.setUpdatesEnabled(True)
            fails = sum(r.status.value == "fail" for r in results)
            warns = sum(r.status.value == "warn" for r in results)
            self.doctor_status.setText(
                f"✗ {fails} error(es), {warns} aviso(s)" if fails else f"✓ Todo correcto ({warns} aviso(s))")

        def failed(err: str) -> None:
            self.b_doctor.setEnabled(True)
            self.b_first_check.setEnabled(True)
            self.doctor_status.setText(f"✗ No se pudo ejecutar el diagnóstico: {err}")

        self.ctx.run("Diagnóstico", lambda p: be.run_doctor(p), on_done=done, on_error=failed)

    def load_models(self) -> None:
        be = self.ctx.backend
        self.b_models.setEnabled(False)

        def done(models: list[Any]) -> None:
            self.b_models.setEnabled(True)
            cur = be.app_cfg.llm.generation_model
            self.model_combo.clear()
            for m in models:
                if m.generates:
                    self.model_combo.addItem(f"{m.name}", m.name)
            i = self.model_combo.findData(cur)
            self.model_combo.setCurrentIndex(max(i, 0))
            n = self.model_combo.count()
            self.conn.set(f"Conectado · {n} modelo(s)", "success")
            self.model_label.setText(f"{n} modelo(s) de generación instalado(s)")

        def failed(err: str) -> None:
            self.b_models.setEnabled(True)
            self.conn.set("Ollama no responde", "danger")
            self.model_label.setText(f"✗ {err}")

        self.ctx.run("Modelos de Ollama", lambda p: be.list_models(p), on_done=done, on_error=failed)

    def use_model(self) -> None:
        name = self.model_combo.currentData() or self.model_combo.currentText()
        try:
            self.ctx.backend.set_generation_model(name)
        except ConfigError as exc:
            error_box(self, "Modelo", str(exc))
            return
        self._show_current_model()
        self.ctx.bus.configChanged.emit()
        self.ctx.bus.message.emit(f"Modelo activo: {name}", 5000)

    # ------------------------------------------------------------------ pesos del ranking
    def _build_weights(self) -> QWidget:
        w, page = self._page()
        card = Card("Pesos del ranking")
        page.addWidget(card, 1)
        v = card.body
        self.weights_info = QLabel()
        self.weights_info.setWordWrap(True)
        v.addWidget(self.weights_info)
        self.weights = QTableWidget(0, 4)
        self.weights.setHorizontalHeaderLabels(["Factor", "Configuración", "Aprendido", "Cambio"])
        self.weights.setAccessibleName("Pesos del ranking")
        self.weights.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.weights.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.weights.verticalHeader().setVisible(False)
        self.weights.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.weights, 1)
        row = QHBoxLayout()
        self.weights_msg = QLabel()
        self.b_train = QPushButton("Entrenar con mi feedback")
        self.b_train.setObjectName("primary")
        self.b_train.clicked.connect(self.train_weights)
        self.b_reset = QPushButton("Restablecer pesos")
        self.b_reset.clicked.connect(self.reset_weights)
        row.addWidget(self.weights_msg, 1)
        row.addWidget(self.b_train)
        row.addWidget(self.b_reset)
        v.addLayout(row)
        return w

    def refresh_weights(self) -> None:
        info = self.ctx.backend.weights_info()
        lw = info["learned"]
        n = info["likes"] + info["dislikes"]
        text = (f"Valoraciones utilizables: {info['likes']} «me gusta» y {info['dislikes']} «no me gusta». "
                f"Hacen falta {info['min_ratings']} (≥{info['min_per_class']} de cada tipo). "
                "Regla: parte de los pesos de la configuración y da más peso a los factores que más "
                "distinguen las ofertas que te gustan de las que no.")
        if lw is not None:
            text += f" Entrenado el {lw.trained_at[:10]} con {lw.n} valoraciones (acierto {lw.accuracy:.0%})."
            if not info["enabled"]:
                text += " ⚠ Desactivado por matching.use_learned_weights."
        self.weights_info.setText(text)
        self.weights.setRowCount(len(info["base"]))
        for i, (k, base) in enumerate(info["base"].items()):
            new = lw.weights.get(k) if lw is not None else None
            vals = [k, f"{base:.3f}", "—" if new is None else f"{new:.3f}",
                    "" if new is None else f"{new - base:+.3f}"]  # fmt: skip
            for j, val in enumerate(vals):
                self.weights.setItem(i, j, QTableWidgetItem(val))
        self.b_train.setEnabled(n >= info["min_ratings"])
        self.b_reset.setEnabled(lw is not None)

    def train_weights(self) -> None:
        be = self.ctx.backend
        self.b_train.setEnabled(False)

        def done(lw: Any) -> None:
            self.weights_msg.setText(f"✓ Entrenado con {lw.n} valoraciones. Ofertas re-puntuadas.")
            self.refresh_weights()
            self.ctx.bus.jobsChanged.emit()

        def failed(err: str) -> None:
            self.weights_msg.setText(f"⚠ {err}")
            self.refresh_weights()

        self.ctx.run("Entrenar pesos", lambda p: be.train_weights(p), on_done=done, on_error=failed)

    def reset_weights(self) -> None:
        be = self.ctx.backend
        self.b_reset.setEnabled(False)

        def done(_had: Any) -> None:
            self.weights_msg.setText("✓ Pesos restablecidos a la configuración. Ofertas re-puntuadas.")
            self.refresh_weights()
            self.ctx.bus.jobsChanged.emit()

        self.ctx.run("Restablecer pesos", lambda p: be.reset_weights(p), on_done=done,
                     on_error=lambda e: self.weights_msg.setText(f"✗ {e}"))

    # ------------------------------------------------------------------ perfil
    def _build_profile(self) -> QWidget:
        w, page = self._page()
        card = Card("Perfil de búsqueda")
        page.addWidget(card, 1)
        v = card.body
        self.profile_tabs = QTabWidget()
        self.form = ProfileForm(ProfileConfig)
        self.yaml = QPlainTextEdit()
        self.yaml.setAccessibleName("YAML del perfil")
        self.yaml_status = QLabel()
        yw = QWidget()
        yl = QVBoxLayout(yw)
        yl.addWidget(self.yaml, 1)
        yl.addWidget(self.yaml_status)
        self.profile_tabs.addTab(self.form, "Formulario")
        self.profile_tabs.addTab(yw, "YAML")
        v.addWidget(self.profile_tabs, 1)
        row = QHBoxLayout()
        self.profile_msg = QLabel()
        self.b_reload = QPushButton("Descartar cambios")
        self.b_reload.clicked.connect(self.load_profile)
        self.b_save = QPushButton("Guardar perfil")
        self.b_save.setObjectName("primary")
        self.b_save.clicked.connect(self.save_profile)
        row.addWidget(self.profile_msg, 1)
        row.addWidget(self.b_reload)
        row.addWidget(self.b_save)
        v.addLayout(row)
        self._yaml_timer = debounce(self, 500, self._check_yaml)
        self.yaml.textChanged.connect(self._yaml_timer.start)
        self.profile_tabs.currentChanged.connect(self._sync_tabs)
        self._last_tab = 0
        return w

    def load_profile(self) -> None:
        be = self.ctx.backend
        try:
            self.form.set_data(be.load_profile().model_dump())
        except ConfigError as exc:
            self.profile_msg.setText(f"El perfil actual no es válido: {exc}")
        self.yaml.setPlainText(be.profile_text())
        self.profile_msg.setText("")
        self._check_yaml()

    def _check_yaml(self) -> None:
        try:
            self.ctx.backend.check_profile_text(self.yaml.toPlainText())
            self.yaml_status.setText("✓ YAML válido")
        except ConfigError as exc:
            self.yaml_status.setText(f"✗ {exc}")

    def _sync_tabs(self, idx: int) -> None:
        """Al cambiar de pestaña se pasa lo editado: formulario → YAML (guardando) o YAML → formulario."""
        prev, self._last_tab = self._last_tab, idx
        if prev == idx:
            return
        be = self.ctx.backend
        if prev == 1 and idx == 0:  # YAML → formulario
            try:
                cfg = be.check_profile_text(self.yaml.toPlainText())
            except ConfigError:
                self.profile_msg.setText("El YAML tiene errores: el formulario muestra el último perfil guardado.")
                return
            self.form.set_data(cfg.model_dump())

    def save_profile(self) -> None:
        be = self.ctx.backend
        try:
            if self.profile_tabs.currentIndex() == 0:
                be.save_profile_data(self.form.get_data())
            else:
                be.save_profile_text(self.yaml.toPlainText())
        except ConfigError as exc:
            self.profile_msg.setText("✗ No se guardó (hay errores).")
            error_box(self, "Perfil no válido", str(exc))
            return
        self.load_profile()
        self.profile_msg.setText("✓ Perfil guardado. Ejecuta «Buscar ahora» para reclasificar.")
        self.ctx.bus.configChanged.emit()
        self.ctx.bus.message.emit("Perfil guardado", 4000)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        if not self.yaml.toPlainText():
            self.load_profile()
        self.refresh_weights()

