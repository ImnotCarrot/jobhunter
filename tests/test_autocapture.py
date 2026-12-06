"""Captura con un clic: escritorio simulado, sin navegador ni teclas reales."""

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from jobhunter.db.models import Job
from jobhunter.pipeline.complete import CompletionError
from jobhunter.ui.autocapture import TIMEOUT_S, AutoCapture, title_matches
from jobhunter.ui.main_window import MainWindow

BROWSER = (10, "Desarrollador Java - Acme - Brave", "brave.exe")


class FakeDesktop:
    def __init__(self, page: str) -> None:
        self.page = page
        self.front = (1, "JobHunter", "python.exe")
        self.keys: list[str] = []
        self.focused: list[int] = []

    def foreground(self):
        return self.front

    def send_ctrl(self, key: str) -> None:
        self.keys.append(key)
        if key == "C":
            QGuiApplication.clipboard().setText(self.page)

    def focus(self, hwnd: int) -> None:
        self.focused.append(hwnd)

    def allow_foreground(self) -> None:
        pass


def check(text: str) -> None:
    if "oferta buena" not in text:
        raise CompletionError("No es la oferta.", mismatch=True)


@pytest.fixture
def run(qtbot):
    def build(page: str):
        window = QWidget()
        qtbot.addWidget(window)
        desktop, now, out = FakeDesktop(page), [0.0], []
        cap = AutoCapture(desktop, window, "https://example.com", "Desarrollador Java", check,
                          lambda url: True, clock=lambda: now[0], cover=False)  # fmt: skip
        cap.succeeded.connect(lambda t: out.append(("ok", t)))
        cap.failed.connect(lambda r: out.append(("fail", r)))
        QGuiApplication.clipboard().setText("lo que tenía copiado")
        cap.start()
        cap._timer.stop()  # los tics los da el test

        def advance(seconds: float) -> None:
            for _ in range(int(seconds * 10)):
                now[0] += 0.1
                cap.tick()

        return cap, desktop, out, advance

    return build


def test_title_matches_job_or_adzuna() -> None:
    assert title_matches("Desarrollador/a Java - Brave", "Desarrollador Java")
    assert title_matches("adzuna.es/land/ad/1", "QA")
    assert not title_matches("Bandeja de entrada - Brave", "Desarrollador Java")


def test_copies_closes_tab_and_restores_clipboard(run) -> None:
    cap, desktop, out, advance = run("oferta buena y completa")
    advance(1)
    assert not desktop.keys  # el navegador aún no está delante
    desktop.front = BROWSER
    advance(3)
    assert desktop.keys == ["A", "C", "W"]
    assert out == [("ok", "oferta buena y completa")]
    assert desktop.focused and not cap.running
    assert QGuiApplication.clipboard().text() == "lo que tenía copiado"


def test_never_closes_a_tab_with_other_text(run) -> None:
    _, desktop, out, advance = run("otra cosa")
    desktop.front = BROWSER
    advance(TIMEOUT_S + 1)
    assert "W" not in desktop.keys and desktop.keys.count("C") > 1
    assert out == [("fail", "No es la oferta.")]
    assert QGuiApplication.clipboard().text() == "lo que tenía copiado"


def test_stops_typing_when_the_window_changes(run) -> None:
    _, desktop, out, advance = run("oferta buena")
    desktop.front = BROWSER
    advance(0.5)
    desktop.front = (20, "Documento - Word", "winword.exe")
    advance(3)
    assert not desktop.keys and out[0][0] == "fail"


def test_ignores_other_programs_and_tabs(run) -> None:
    _, desktop, out, advance = run("oferta buena")
    for front in ((5, "Desarrollador Java", "notepad.exe"), (6, "Correo - Brave", "brave.exe")):
        desktop.front = front
        advance(3)
    assert not desktop.keys and not out


@pytest.mark.parametrize(
    ("url", "opened"),
    [("https://www.adzuna.es/details/1", True), ("https://www.linkedin.com/jobs/view/1", False),
     ("https://jooble.org/desc/1?ckey=junior", False)],
)
def test_opening_a_job_captures_it(ui_env, monkeypatch, url: str, opened: bool) -> None:
    with ui_env.sf() as s:
        job = s.get(Job, 1)
        job.description_text, job.source_meta = "corta", {"truncated_description": True}
        job.url = url
        s.commit()
    urls: list[str] = []
    monkeypatch.setattr("jobhunter.ui.widgets.complete_bar.open_url",
                        lambda u: urls.append(u) or True)  # fmt: skip
    monkeypatch.setattr("jobhunter.ui.autocapture.Cover", None)  # sin cubierta en los tests
    monkeypatch.setattr("jobhunter.ui.autocapture.QGuiApplication.screens", lambda: [])
    window = MainWindow(ui_env.ctx)
    ui_env.qtbot.addWidget(window)
    window.detail.complete_bar.desktop = FakeDesktop("")
    assert not urls  # arrancar no captura nada
    window.show_job(1)
    bar = window.detail.complete_bar
    ui_env.qtbot.waitUntil(lambda: bar.capture is not None if opened else bar.armed, timeout=2000)
    assert urls == ([url] if opened else [])
    window.go_back()
    if opened:
        bar.capture.cancel()
