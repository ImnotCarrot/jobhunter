"""Vistas Qt con servicios reales sobre BD en memoria; lo pesado (LLM, red, Chromium) mockeado."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from conftest import make_pdf
from PySide6.QtCore import Qt

from jobhunter.cv.validate import ValidationReport, Violation
from jobhunter.db.models import Application, ApplicationState, Document, DocumentKind
from jobhunter.services.jobs import ManualAddResult, RunRow, SourceRow
from jobhunter.ui.main_window import MainWindow
from jobhunter.ui.views.applications import ApplicationsView
from jobhunter.ui.views.documents import DocumentsView
from jobhunter.ui.views.inbox import InboxView
from jobhunter.ui.views.job_detail import JobDetailView
from jobhunter.ui.views.settings import SettingsView
from jobhunter.ui.views.sources import ManualOfferDialog, SourcesView


def activate(env, w) -> None:
    """Los atajos de teclado solo se disparan con la ventana activa."""
    w.show()
    w.activateWindow()
    env.qtbot.waitUntil(w.isActiveWindow, timeout=3000)


def wait_idle(env) -> None:
    env.qtbot.waitUntil(lambda: not env.ctx.runner.busy, timeout=8000)


def titles(view: InboxView) -> list[str]:
    return [r.title for r in view.model.rows]


def fake_docs(env, monkeypatch) -> list[str]:
    """CV y carta falsos: escriben PDF reales y filas en `documents`."""
    calls: list[str] = []

    def add_doc(job_id: int, kind: DocumentKind, name: str) -> int:
        pdf = env.data_dir / "output" / str(job_id) / name
        make_pdf(pdf, name)
        with env.sf() as s:
            from sqlalchemy import func, select

            v = s.scalar(select(func.max(Document.version)).where(
                Document.job_id == job_id, Document.kind == kind)) or 0  # fmt: skip
            s.add(Document(job_id=job_id, kind=kind, version=v + 1, path_pdf=str(pdf),
                           validator_report={"ok": True, "errors": [], "warnings": []}))  # fmt: skip
            s.commit()
        return v + 1

    def tailor_cv(job_id, *, mode, lang, instructions, progress=None):
        calls.append(f"cv:{job_id}:{mode}:{lang}:{instructions}")
        progress and progress("Generando el PDF…")
        return SimpleNamespace(exported=True, version=add_doc(job_id, DocumentKind.CV, "cv.pdf"),
                               report=ValidationReport())  # fmt: skip

    def generate_letter(job_id, *, mode, lang, note, progress=None):
        calls.append(f"letter:{job_id}:{note}")
        return SimpleNamespace(exported=True,
                               version=add_doc(job_id, DocumentKind.LETTER, "letter.pdf"),
                               report=ValidationReport())  # fmt: skip

    monkeypatch.setattr(env.backend, "tailor_cv", tailor_cv)
    monkeypatch.setattr(env.backend, "generate_letter", generate_letter)
    return calls


# --------------------------------------------------------------------------- Bandeja


def test_inbox_source_filter_lists_only_enabled_working_sources(ui_env) -> None:
    cfg = ui_env.backend.app_cfg
    # remotive desactivada (aunque tuviera ofertas), tecnoempleo sin verificar, eures nueva.
    cfg.collection.enabled_sources = ["manual", "lever", "tecnoempleo", "eures"]
    v = InboxView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.reload()
    names = [v.f_source.itemData(i) for i in range(1, v.f_source.count())]
    assert names == ["eures", "lever", "manual"]


def test_inbox_order_filters_and_counter(ui_env) -> None:
    v = InboxView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.reload()
    assert titles(v) == ["Junior Python Developer", "Backend Intern", "QA Trainee"]  # por score
    assert "1 nueva(s) desde tu última sesión" in v.counter.text()
    assert v.model.is_new(v.model.rows[0]) and not v.model.is_new(v.model.rows[1])

    v.f_source.setCurrentIndex(v.f_source.findData("lever"))
    assert titles(v) == ["Backend Intern"]
    v.f_source.setCurrentIndex(0)
    v.f_seniority.setCurrentIndex(v.f_seniority.findData("junior"))
    v.f_date.setCurrentIndex(v.f_date.findData(7))  # combinados: junior + últimos 7 días
    assert titles(v) == ["Junior Python Developer"]
    v.f_date.setCurrentIndex(0)
    v.f_seniority.setCurrentIndex(0)
    v.f_remote.setCurrentIndex(v.f_remote.findData("onsite"))
    assert titles(v) == ["QA Trainee"]
    v.f_remote.setCurrentIndex(0)
    v.f_company.setText("glob")
    ui_env.qtbot.waitUntil(lambda: titles(v) == ["Backend Intern"], timeout=2000)


def test_inbox_quick_actions_and_keyboard(ui_env) -> None:
    v = InboxView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    activate(ui_env, v)
    v.reload()
    v.table.selectRow(0)
    opened: list[int] = []
    v.jobActivated.connect(opened.append)

    v.b_interest.click()
    assert [r.state for r in v.model.rows][0] == "interesting"
    v.b_like.click()
    assert v.model.rows[0].feedback == "like"

    v.table.setFocus()
    v.table.selectRow(1)
    ui_env.qtbot.keyClick(v.table, Qt.Key.Key_D)  # atajo: descartar
    assert "Backend Intern" not in titles(v)  # las descartadas salen de la bandeja
    v.table.selectRow(0)
    ui_env.qtbot.keyClick(v.table, Qt.Key.Key_K)  # atajo: dislike → oculta
    assert "Junior Python Developer" not in titles(v)
    v.table.selectRow(0)
    ui_env.qtbot.keyClick(v.table, Qt.Key.Key_Return)
    assert opened == [3]
    with ui_env.sf() as s:
        states = {a.job_id: a.state for a in s.query(Application)}
    assert states == {1: ApplicationState.INTERESTING, 2: ApplicationState.DISCARDED}


# --------------------------------------------------------------------------- Detalle


def test_detail_shows_breakdown_notes_and_opens_link(ui_env, monkeypatch) -> None:
    v = JobDetailView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.load(1)
    assert "Junior Python Developer" in v.title.text()
    assert "Buscamos junior" in v.desc.toPlainText()
    score = v.score.toPlainText()
    assert "Lo cubres" in score and "Python" in score and "Te falta" in score and "AWS" in score
    assert "Cubres 2/3" in score

    opened: list[str] = []
    monkeypatch.setattr("jobhunter.ui.views.job_detail.open_url", lambda u: opened.append(u) or True)
    v.b_link.click()
    assert opened == ["https://example.com/1"]

    v.notes.setPlainText("Hablar con Ana")
    ui_env.qtbot.waitUntil(lambda: ui_env.backend.job_detail(1).notes == "Hablar con Ana",
                           timeout=3000)  # guardado diferido
    v.state.setCurrentIndex(v.state.findData("interesting"))
    v.state.activated.emit(v.state.currentIndex())
    assert ui_env.backend.job_detail(1).state == "interesting"


# --------------------------------------------------------------------------- flujo completo


def test_full_flow_new_job_cv_letter_review_ready(ui_env, monkeypatch) -> None:
    calls = fake_docs(ui_env, monkeypatch)
    w = MainWindow(ui_env.ctx)
    ui_env.qtbot.addWidget(w)
    activate(ui_env, w)
    # 1. oferta nueva en la bandeja → ficha
    w.inbox.table.selectRow(0)
    ui_env.qtbot.keyClick(w.inbox.table, Qt.Key.Key_Return)
    assert w.stack.currentWidget() is w.detail and w.detail.job_id == 1
    assert not w.detail.b_ready.isEnabled()  # sin documentos no se puede marcar lista

    # 2. generar CV (modo full, español, con indicación) en el worker
    w.detail.mode.setCurrentIndex(w.detail.mode.findData("full"))
    w.detail.lang.setCurrentIndex(w.detail.lang.findData("es"))
    w.detail.hint.setText("más breve")
    w.detail.b_cv.click()
    assert ui_env.ctx.runner.busy  # no bloquea: la tarea va al worker
    wait_idle(ui_env)
    assert calls[0] == "cv:1:full:es:más breve"
    assert ui_env.backend.job_detail(1).state == "preparing"
    assert not w.detail.b_ready.isEnabled()  # aún falta la carta

    # 3. generar carta
    w.detail.b_letter.click()
    wait_idle(ui_env)
    assert calls[1] == "letter:1:más breve"
    assert w.detail.b_ready.isEnabled()

    # 4. revisar en Documentos (los PDF se cargan en el visor nativo)
    w.detail.b_docs.click()
    assert w.stack.currentWidget() is w.documents
    assert w.documents.cv_pdf.page_count == 1 and w.documents.letter_pdf.page_count == 1
    assert "informe" in w.documents.cv_report_box.summary.text().lower()  # el doble no escribe report.json

    # 5. marcar como lista sin tocar la terminal
    w.documents.b_ready.click()
    assert ui_env.backend.job_detail(1).state == "ready"
    w.nav.setCurrentRow(2)
    assert [r.state for r in w.applications.model.rows] == ["ready"]


# --------------------------------------------------------------------------- Documentos


class FakeEditor:
    def __init__(self) -> None:
        self.checked: list[tuple[str, str]] = []

    def texts(self):
        return [("summary", "summary", "Resumen original"),
                ("experience[e].bullets[b1]", "bullet", "Hice una API")]  # fmt: skip

    def check(self, path, text):
        self.checked.append((path, text))
        if "Kubernetes" in text:
            return [Violation("tech", path, text, "Kubernetes no está en tu CV", "error")]
        return []


def test_documents_live_revalidation_and_exports(ui_env, monkeypatch) -> None:
    fake_docs(ui_env, monkeypatch)
    be, ctx = ui_env.backend, ui_env.ctx
    for kind, name in ((DocumentKind.CV, "cv.pdf"), (DocumentKind.LETTER, "letter.pdf")):
        make_pdf(ui_env.data_dir / "output" / "1" / name)
        with ui_env.sf() as s:
            s.add(Document(job_id=1, kind=kind, version=1, path_pdf="x.pdf",
                           validator_report={"ok": True}))  # fmt: skip
            s.commit()
    editor = FakeEditor()
    saved: list[str] = []
    exported: list[tuple[str, dict]] = []
    monkeypatch.setattr(be, "open_cv_editor", lambda jid: editor)
    monkeypatch.setattr(be, "letter_text", lambda jid: "Hola,\n\nUn párrafo.\n\nSaludos")
    monkeypatch.setattr(be, "letter_checker", lambda jid: (
        lambda text: ValidationReport([Violation("cliche", "letter", "apasionado", "cliché",
                                                 "warning")] if "apasionado" in text else [])))  # fmt: skip
    monkeypatch.setattr(be, "save_letter_text", lambda jid, t: saved.append(t))
    monkeypatch.setattr(be, "export_manual_cv", lambda ed, edits, p=None: (
        exported.append(("cv", edits))
        or SimpleNamespace(version=2, report=ValidationReport())))  # fmt: skip
    monkeypatch.setattr(be, "export_letter", lambda jid, p=None: SimpleNamespace(
        version=2, report=ValidationReport()))

    v = DocumentsView(ctx)
    ui_env.qtbot.addWidget(v)
    v.load(1)
    assert v.cv_list.count() == 2

    # edición del CV: aviso en vivo (no bloquea) y exportación con lo editado
    v.cv_list.setCurrentRow(1)
    v.cv_text.setPlainText("Hice una API con Kubernetes")
    ui_env.qtbot.waitUntil(lambda: v.cv_live.topLevelItemCount() == 1, timeout=3000)
    assert v.cv_live.severities() == ["warning"]  # en tu texto es aviso, no error
    v.b_export_cv.click()
    wait_idle(ui_env)
    assert exported == [("cv", {"experience[e].bullets[b1]": "Hice una API con Kubernetes"})]

    # carta: revalidación en vivo y exportación
    v.letter_text.setPlainText("Hola,\n\nSoy apasionado.\n\nSaludos")
    ui_env.qtbot.waitUntil(lambda: v.letter_live.topLevelItemCount() == 1, timeout=3000)
    assert "1 aviso" in v.letter_words.text()
    v.b_export_letter.click()
    wait_idle(ui_env)
    assert saved == ["Hola,\n\nSoy apasionado.\n\nSaludos"]


def test_documents_regenerate_with_hint(ui_env, monkeypatch) -> None:
    calls = fake_docs(ui_env, monkeypatch)
    v = DocumentsView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.load(1)  # aún sin documentos: el visor muestra el aviso y la regeneración funciona
    assert v.cv_pdf.page_count == 0
    v.hint.setText("destaca el proyecto final")
    v.b_regen_cv.click()
    v.b_regen_letter.click()
    wait_idle(ui_env)
    assert calls == ["cv:1:light:None:destaca el proyecto final", "letter:1:destaca el proyecto final"]
    v.load(1)
    assert v.cv_pdf.page_count == 1


# --------------------------------------------------------------------------- Candidaturas


def test_applications_table_kanban_stale_and_move(ui_env, monkeypatch) -> None:
    be = ui_env.backend
    be.set_state(1, "applied")
    be.set_state(2, "interview")
    old = datetime.now(UTC) - timedelta(days=30)
    with ui_env.sf() as s:  # la candidatura enviada lleva 30 días sin novedades
        s.query(Application).filter_by(job_id=1).one().updated_at = old
        s.commit()
    errors: list[str] = []
    monkeypatch.setattr("jobhunter.ui.views.applications.error_box",
                        lambda parent, title, text: errors.append(text))

    v = ApplicationsView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.show()
    v.refresh()
    by_job = {r.job_id: r for r in v.model.rows}
    assert by_job[1].stale and not by_job[2].stale
    assert v.alert.isVisible() and "1 candidatura" in v.alert.text()
    stale_row = [r.job_id for r in v.model.rows].index(1)
    bg = v.model.data(v.model.index(stale_row, 0), Qt.ItemDataRole.BackgroundRole)
    assert bg is not None  # fila resaltada

    assert v.view_switch.mode() == "kanban"  # vista por defecto
    assert v.columns["applied"].count() == 1 and v.columns["interview"].count() == 1
    assert "sin novedades" in v.columns["applied"].item(0).text()

    v._move(2, "offer")  # soltar una tarjeta en otra columna
    assert be.job_detail(2).state == "offer" and v.columns["offer"].count() == 1
    v._move(2, "ready")  # «lista» sin CV ni carta: se rechaza y se avisa
    assert errors and "Falta" in errors[0] and be.job_detail(2).state == "offer"


# --------------------------------------------------------------------------- Fuentes


def test_sources_search_now_and_manual_dialog(ui_env, monkeypatch) -> None:
    be, ctx = ui_env.backend, ui_env.ctx
    now = datetime.now(UTC)
    run = RunRow(1, "greenhouse", now, now, "partial", 10, 2, 0, ["[acme] timeout"])
    monkeypatch.setattr(be, "sources_overview", lambda: [SourceRow("greenhouse", True, 5, run)])
    monkeypatch.setattr(be, "runs", lambda limit=50: [run])
    searched: list[int] = []
    monkeypatch.setattr(be, "search_now", lambda progress=None: (
        searched.append(1), progress and progress("Fuente 1/1: greenhouse…"),
        SimpleNamespace(new=3, analyzed=2, scored=9, failed=["remoteok"], mail_new=2,
                        notes=[]))[-1])
    messages: list[str] = []
    ctx.bus.message.connect(lambda text, ms: messages.append(text))
    changed: list[int] = []
    ctx.bus.jobsChanged.connect(lambda: changed.append(1))

    v = SourcesView(ctx)
    ui_env.qtbot.addWidget(v)
    v.refresh()
    assert v.sources.item(0, 0).text() == "greenhouse" and "Parcial" in v.sources.item(0, 4).text()
    v.runs.selectRow(0)
    assert "timeout" in v.errors.toPlainText()

    v.b_search.click()  # «Buscar ahora» corre en el worker
    assert ctx.runner.busy
    wait_idle(ui_env)
    assert searched == [1] and changed
    assert any("3 nueva(s)" in m and "remoteok" in m and "2 del correo" in m for m in messages)

    # «Analizar pendientes» (correo + análisis de todas + puntuación): tarea aparte en el worker
    pending: list[int] = []
    monkeypatch.setattr(be, "process_pending", lambda progress=None: (
        pending.append(1), SimpleNamespace(mail_new=2, analyzed=7, scored=40, notes=[]))[-1])
    v.b_pending.click()
    v.b_pending.click()  # un segundo clic con la primera en marcha no encola otra
    wait_idle(ui_env)
    assert pending == [1]
    assert any("2 nueva(s) del correo, 7 analizada(s), 40 puntuada(s)" in m for m in messages)

    # alta manual: la URL no se puede descargar → se vuelve a pedir pegando el texto
    from jobhunter.sources.manual import ManualNeedsText

    attempts: list[dict] = []

    def add_manual(*, progress=None, **kw):
        attempts.append(kw)
        if not kw["text"]:
            raise ManualNeedsText("Pega el texto de la oferta")
        return ManualAddResult(9, "new", "Dev", "Acme", "junior", "", "")

    monkeypatch.setattr(be, "add_manual", add_manual)

    def fake_exec(self):
        self.text.setPlainText("Texto pegado de la oferta")
        return ManualOfferDialog.DialogCode.Accepted

    monkeypatch.setattr(ManualOfferDialog, "exec", fake_exec)
    v._submit_manual({"url": "https://linkedin.com/x", "text": "", "title": "", "company": ""})
    wait_idle(ui_env)
    ui_env.qtbot.waitUntil(lambda: len(attempts) == 2, timeout=3000)
    wait_idle(ui_env)
    assert attempts[1]["text"] == "Texto pegado de la oferta"
    assert any("Añadida: #9" in m for m in messages)


def test_manual_dialog_requires_url_or_text(qtbot) -> None:
    d = ManualOfferDialog()
    qtbot.addWidget(d)
    d.accept()
    assert d.result() != d.DialogCode.Accepted and "Indica una URL" in d.hint.text()
    d.text.setPlainText("oferta")
    d.accept()
    assert d.result() == d.DialogCode.Accepted


# --------------------------------------------------------------------------- Ajustes


def test_settings_doctor_model_and_profile(ui_env, monkeypatch) -> None:
    from jobhunter.config import load_app_config, load_profile
    from jobhunter.doctor import CheckResult, Status
    from jobhunter.services.settings import ModelInfo

    be, ctx = ui_env.backend, ui_env.ctx
    results = [CheckResult("Ollama", Status.OK, "responde"),
               CheckResult("GPU", Status.WARN, "parcial", "Actualiza el driver")]  # fmt: skip
    monkeypatch.setattr(be, "run_doctor", lambda progress=None: results)
    monkeypatch.setattr(be, "list_models", lambda progress=None: [
        ModelInfo("qwen-test:7b", 4.0, ["completion"]), ModelInfo("embed:latest", 1.0, ["embedding"])])

    v = SettingsView(ctx)
    ui_env.qtbot.addWidget(v)
    v.show()
    v.b_doctor.click()
    ui_env.qtbot.waitUntil(lambda: v.doctor.rowCount() == 2, timeout=5000)
    assert v.doctor.item(1, 1).text() == "Aviso" and v.doctor.item(1, 3).text() == "Actualiza el driver"
    assert "1 aviso" in v.doctor_status.text()

    v.b_models.click()
    ui_env.qtbot.waitUntil(lambda: v.model_combo.count() == 1, timeout=5000)  # solo generación
    v.use_model()
    assert load_app_config(ui_env.paths.app_yaml).llm.generation_model == "qwen-test:7b"
    assert be.app_cfg.llm.generation_model == "qwen-test:7b"

    # perfil: formulario → guardar → fichero válido con el cambio
    v.load_profile()
    data = v.form.get_data()
    assert "roles_include" in data["search"]
    v.form.set_data({"search": {"roles_include": ["backend", "python"], "max_years_required": 2,
                                "work_modes_ok": ["remote"]}})  # fmt: skip
    v.profile_tabs.setCurrentIndex(0)
    v.save_profile()
    prof = load_profile(ui_env.paths.profile_yaml)
    assert prof.search.roles_include == ["backend", "python"] and prof.search.max_years_required == 2
    assert prof.search.work_modes_ok == ["remote"]

    # YAML inválido: aviso en vivo y no se guarda
    v.profile_tabs.setCurrentIndex(1)
    v.yaml.setPlainText("search: [")
    ui_env.qtbot.waitUntil(lambda: "YAML inválido" in v.yaml_status.text(), timeout=3000)
    errors: list[str] = []
    monkeypatch.setattr("jobhunter.ui.views.settings.error_box", lambda p, t, m: errors.append(m))
    v.save_profile()
    assert errors and load_profile(ui_env.paths.profile_yaml).search.max_years_required == 2


# --------------------------------------------------------------------------- accesibilidad


def test_keyboard_navigation_and_focus(ui_env) -> None:
    from PySide6.QtWidgets import QApplication, QPushButton

    w = MainWindow(ui_env.ctx)
    ui_env.qtbot.addWidget(w)
    activate(ui_env, w)
    for i, page in enumerate((w.inbox, w.documents, w.applications, w.sources, w.settings)):
        ui_env.qtbot.keyClick(w, Qt.Key(Qt.Key.Key_1 + i), Qt.KeyboardModifier.ControlModifier)
        assert w.stack.currentWidget() is page, f"Ctrl+{i + 1}"

    # todos los botones y campos son alcanzables con Tab y tienen nombre accesible o texto
    for btn in w.findChildren(QPushButton):
        assert btn.focusPolicy() & Qt.FocusPolicy.TabFocus, btn.text()
        assert btn.text() or btn.accessibleName()

    ui_env.qtbot.keyClick(w, Qt.Key.Key_1, Qt.KeyboardModifier.ControlModifier)
    w.inbox.f_source.setFocus()
    seen = {QApplication.focusWidget()}
    for _ in range(6):
        ui_env.qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        seen.add(QApplication.focusWidget())
    assert len(seen) >= 5  # Tab recorre filtros, tabla y botones

    # F5 refresca y Ctrl+T abre el panel de tareas
    ui_env.qtbot.keyClick(w, Qt.Key.Key_T, Qt.KeyboardModifier.ControlModifier)
    assert w.dock.isVisible()


def test_high_contrast_skips_stylesheet(qtbot, monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    from jobhunter.ui import app as ui_app

    qapp = QApplication.instance()
    monkeypatch.setattr(ui_app, "high_contrast", lambda: True)
    qapp.setStyleSheet("")
    ui_app.apply_style(qapp)
    assert qapp.styleSheet() == ""
    monkeypatch.setattr(ui_app, "high_contrast", lambda: False)
    ui_app.apply_style(qapp)
    assert "QPushButton:focus" in qapp.styleSheet()  # foco visible
    qapp.setStyleSheet("")


def test_profile_form_roundtrip(qtbot) -> None:
    from jobhunter.config import ProfileConfig
    from jobhunter.ui.widgets.profile_form import ProfileForm

    f = ProfileForm(ProfileConfig)
    qtbot.addWidget(f)
    data = ProfileConfig().model_dump()
    data["candidate"]["languages"] = [{"lang": "es", "level": "nativo"}]
    data["search"]["max_years_required"] = 2
    f.set_data(data)
    out = f.get_data()
    assert out["candidate"]["languages"] == [{"lang": "es", "level": "nativo"}]
    assert out["search"]["max_years_required"] == 2
    ProfileConfig.model_validate(out)  # lo que devuelve el formulario siempre valida


def test_pdf_panel_loads_and_reloads(qtbot, tmp_path) -> None:
    from jobhunter.ui.widgets.pdf_view import PdfPanel

    p = PdfPanel("CV")
    qtbot.addWidget(p)
    assert not p.load(tmp_path / "nada.pdf") and p.page_count == 0
    pdf = tmp_path / "cv.pdf"
    make_pdf(pdf)
    assert p.load(pdf) and p.page_count == 1
    pdf.unlink()  # el visor no retiene el fichero (Windows): se puede borrar/regenerar
    make_pdf(pdf, "otra")
    assert p.load(pdf)


def test_new_counter_is_a_working_button_and_first_session_is_plain_text(ui_env) -> None:
    v = InboxView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.show()
    v.reload()
    assert v.counter.isVisible() and v.counter.isEnabled() and not v.first_session.isVisible()
    assert len(v.model.rows) == 3
    v.counter.click()  # filtra por «desde la última sesión»
    assert titles(v) == ["Junior Python Developer"]
    v.counter.click()  # pulsar otra vez quita el filtro
    assert len(v.model.rows) == 3

    ui_env.ctx.last_session = None  # primera vez: no hay botón que no haga nada
    v.reload()
    assert v.first_session.isVisible() and not v.counter.isVisible()


def test_progress_bar_only_visible_while_working(ui_env) -> None:
    import threading

    w = MainWindow(ui_env.ctx)
    ui_env.qtbot.addWidget(w)
    w.show()
    assert not w.progress.isVisible()
    gate = threading.Event()
    ui_env.ctx.runner.submit("lenta", lambda p: gate.wait(5))
    ui_env.qtbot.waitUntil(w.progress.isVisible, timeout=2000)
    gate.set()
    wait_idle(ui_env)
    ui_env.qtbot.waitUntil(lambda: not w.progress.isVisible(), timeout=2000)


def test_sources_tables_fill_quickly(ui_env, monkeypatch) -> None:
    import time

    now = datetime.now(UTC)
    runs = [RunRow(i, "greenhouse", now, now, "ok", 10, 1, 0, []) for i in range(200)]
    monkeypatch.setattr(ui_env.backend, "sources_overview", lambda: [])
    monkeypatch.setattr(ui_env.backend, "runs", lambda limit=50: runs)
    v = SourcesView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.show()
    t = time.perf_counter()
    v.refresh()
    assert v.runs.rowCount() == 200
    assert time.perf_counter() - t < 0.5  # antes: cada celda recalculaba los anchos


def test_discover_results_dialog_selects_hit(qtbot) -> None:
    from jobhunter.sources.discover import ProbeHit, ProbeReport
    from jobhunter.ui.views.sources import DiscoverResultsDialog

    rep = ProbeReport(hits=[ProbeHit("lever", "acme", 4, "Acme", 2, ["Dev Junior"])], tried=9)
    dlg = DiscoverResultsDialog("Acme", rep)
    qtbot.addWidget(dlg)
    assert dlg.b_add.isEnabled() and dlg.selected().slug == "acme"
    empty = DiscoverResultsDialog("Nada", ProbeReport(tried=9))
    qtbot.addWidget(empty)
    assert not empty.b_add.isEnabled() and "9 pruebas" in empty.info.text()


def test_settings_weights_tab(ui_env, monkeypatch) -> None:
    from types import SimpleNamespace

    be = ui_env.backend
    state = {"learned": None, "likes": 12, "dislikes": 8}
    base = {"skills": 0.35, "embedding": 0.2, "seniority": 0.26, "location": 0.11,
            "language": 0.05}  # fmt: skip

    def info():
        return {"base": base, "learned": state["learned"], "enabled": True, "likes": state["likes"],
                "dislikes": state["dislikes"], "min_ratings": 10, "min_per_class": 3}  # fmt: skip

    def train(progress=None):
        w = {**base, "location": 0.3, "skills": 0.15}
        state["learned"] = SimpleNamespace(weights=w, n=20, accuracy=0.8,
                                           trained_at="2026-12-01T10:00:00")  # fmt: skip
        return state["learned"]

    def reset(progress=None):
        state["learned"] = None
        return True

    monkeypatch.setattr(be, "weights_info", info)
    monkeypatch.setattr(be, "train_weights", train)
    monkeypatch.setattr(be, "reset_weights", reset)
    v = SettingsView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.refresh_weights()
    assert v.weights.rowCount() == 5 and v.weights.item(0, 2).text() == "—"
    assert v.b_train.isEnabled() and not v.b_reset.isEnabled()
    v.b_train.click()
    ui_env.qtbot.waitUntil(lambda: v.weights.item(3, 2).text() == "0.300", timeout=5000)
    assert v.weights.item(3, 3).text() == "+0.190" and v.b_reset.isEnabled()
    v.b_reset.click()
    ui_env.qtbot.waitUntil(lambda: v.weights.item(3, 2).text() == "—", timeout=5000)


def test_inbox_search_button_and_no_search_on_start(ui_env, monkeypatch) -> None:
    from jobhunter.ui.main_window import MainWindow

    be, ctx = ui_env.backend, ui_env.ctx
    searched: list[int] = []
    monkeypatch.setattr(be, "search_now", lambda progress=None: (
        searched.append(1),
        SimpleNamespace(new=1, analyzed=0, scored=0, failed=[], mail_new=0, notes=[]))[-1])
    win = MainWindow(ctx)
    ui_env.qtbot.addWidget(win)
    wait_idle(ui_env)
    assert searched == []  # abrir la app no busca: solo el botón

    win.inbox.b_search.click()  # botón de la Bandeja
    wait_idle(ui_env)
    assert searched == [1]

    ctx.runner.submit("Buscar ahora", lambda p: __import__("time").sleep(0.3), on_done=None,
                      on_error=None)
    win.sources.search_now()  # ya hay una en curso: no se encola otra
    wait_idle(ui_env)
    assert searched == [1]



# --------------------------------------------------------------------------- oferta pegada


def test_paste_offer_adds_job_and_generates_documents(ui_env, monkeypatch) -> None:
    calls = fake_docs(ui_env, monkeypatch)
    # sin red ni LLM: el alta real pasaría por el pipeline completo, aquí basta con la BD
    monkeypatch.setattr("jobhunter.ui.backend.workflow.rerank", lambda *a, **k: None)
    v = JobDetailView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)

    # faltan campos → aviso y nada en cola
    v.p_title.setText("Junior Developer")
    v.p_both.click()
    assert "Falta la empresa" in v.p_msg.text() and not ui_env.ctx.runner.busy

    v.p_company.setText("Acme Soluciones")
    v.p_text.setPlainText("Buscamos desarrollador junior con Python y SQL para nuestro equipo. " * 3)
    v.mode.setCurrentIndex(v.mode.findData("full"))  # las opciones se pueden elegir sin oferta cargada
    v.hint.setText("más breve")
    v.p_both.click()
    wait_idle(ui_env)
    ui_env.qtbot.waitUntil(lambda: len(calls) == 2, timeout=8000)
    wait_idle(ui_env)

    assert v.job_id is not None and v.detail.title == "Junior Developer"
    assert v.detail.company == "Acme Soluciones" and v.detail.source == "manual"
    assert calls == [f"cv:{v.job_id}:full:None:más breve", f"letter:{v.job_id}:más breve"]
    assert v.p_title.text() == "" and v.p_text.toPlainText() == ""  # formulario limpio
    assert v.tabs.currentIndex() == 0


# --------------------------------------------------------------------------- navegación


def test_detail_opens_from_origin_and_goes_back(ui_env) -> None:
    w = MainWindow(ui_env.ctx)
    ui_env.qtbot.addWidget(w)
    activate(ui_env, w)
    w.nav.setCurrentRow(2)
    w.show_job(1)
    assert w.stack.currentWidget() is w.detail and w.nav.currentRow() == 2
    w.detail.b_back.click()
    assert w.stack.currentWidget() is w.applications
    w.show_job(1)
    ui_env.qtbot.keyClick(w.detail.desc, Qt.Key.Key_Escape)
    assert w.stack.currentWidget() is w.applications


def test_sidebar_counts_follow_changes(ui_env) -> None:
    w = MainWindow(ui_env.ctx)
    ui_env.qtbot.addWidget(w)
    pending, active = ui_env.backend.nav_counts()
    assert active == 0 and pending > 0
    ui_env.backend.set_state(1, "interesting")
    ui_env.ctx.bus.jobsChanged.emit()
    assert w.nav.buttons[2].badge.text() == "1"


def test_inbox_quick_view_follows_selection_and_clears_filters(ui_env) -> None:
    v = InboxView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.reload()
    v.table.selectRow(0)
    assert v.quick.title.text() == v.model.rows[0].title
    v.table.selectRow(1)
    assert v.quick.title.text() == v.model.rows[1].title
    assert not v.b_clear.isEnabled()
    v.f_source.setCurrentIndex(v.f_source.findData("lever"))
    assert v.b_clear.isEnabled() and v.f_source.property("active")
    v.b_clear.click()
    assert v.f_source.currentIndex() == 0 and len(v.model.rows) == 3
    v.f_company.setText("no existe")
    ui_env.qtbot.waitUntil(lambda: v.quick.pages.currentIndex() == 0, timeout=3000)


def test_documents_open_menu_and_inspector(ui_env, monkeypatch) -> None:
    fake_docs(ui_env, monkeypatch)
    ui_env.backend.tailor_cv(1, mode="light", lang=None, instructions="")
    opened: list[str] = []
    monkeypatch.setattr("jobhunter.ui.views.documents.open_path", lambda p: opened.append(p) or True)
    v = DocumentsView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.load(1)
    assert v.a_open_cv.isEnabled() and not v.a_open_docx.isEnabled()
    v.a_open_cv.trigger()
    v.a_folder.trigger()
    assert len(opened) == 2
    v.tabs.setCurrentIndex(1)  # la carta: el inspector cambia a su validación
    assert v.reports.currentWidget() is v.letter_report_box


def test_applications_card_selector_menu_and_toggle(ui_env) -> None:
    ui_env.backend.set_state(1, "interesting")
    v = ApplicationsView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.show()
    v.refresh()
    assert not v.column_cards["new"].isVisible()
    lst = v.columns["interesting"]
    card = lst.itemWidget(lst.item(0))
    index = card.combo.findData("preparing")
    card.combo.setCurrentIndex(index)
    card.combo.activated.emit(index)
    ui_env.qtbot.waitUntil(lambda: v.columns["preparing"].count() == 1, timeout=3000)
    moves = v.context_menu(1).actions()[1].menu().actions()
    next(a for a in moves if a.text() == "Descartada").trigger()
    assert ui_env.backend.job_detail(1).state == "discarded"
    v.view_switch.set_mode("table")
    assert v.stack.currentWidget() is v.table


def test_sources_run_single_source_and_error_panel(ui_env, monkeypatch) -> None:
    now = datetime.now(UTC)
    run = RunRow(1, "greenhouse", now, now, "partial", 3, 0, 0, ["acme: 404"])
    be = ui_env.backend
    monkeypatch.setattr(be, "sources_overview", lambda: [SourceRow("greenhouse", True, 3, run)])
    monkeypatch.setattr(be, "runs", lambda limit=50: [run])
    monkeypatch.setattr(be, "fetchable_sources", lambda: ["greenhouse"])
    asked: list[list[str] | None] = []
    monkeypatch.setattr(be, "search_now", lambda p=None, only=None: (
        asked.append(only),
        SimpleNamespace(new=0, analyzed=0, scored=0, failed=[], mail_new=0, notes=[]))[-1])
    v = SourcesView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.show()
    v.refresh()
    v.sources.cellWidget(0, 9).click()
    wait_idle(ui_env)
    assert asked == [["greenhouse"]]
    assert not v.detail_card.isVisible()
    v.runs.selectRow(0)
    assert v.detail_card.isVisible() and "404" in v.errors.toPlainText()


def test_no_mnemonic_ampersands_in_visible_texts(ui_env) -> None:
    from PySide6.QtWidgets import QAbstractButton, QTabBar

    w = MainWindow(ui_env.ctx)
    ui_env.qtbot.addWidget(w)
    texts = [b.text() for b in w.findChildren(QAbstractButton)]
    texts += [bar.tabText(i) for bar in w.findChildren(QTabBar) for i in range(bar.count())]
    assert texts and not [x for x in texts if "&" in x]


def test_settings_empty_state_and_connection_badge(ui_env, monkeypatch) -> None:
    def broken(progress=None):
        raise RuntimeError("sin Ollama")

    monkeypatch.setattr(ui_env.backend, "list_models", broken)
    v = SettingsView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    assert v.doctor_pages.currentWidget() is v.doctor_empty and v.conn.text() == "Sin comprobar"
    v.b_models.click()
    ui_env.qtbot.waitUntil(lambda: v.conn.tone == "danger", timeout=5000)
