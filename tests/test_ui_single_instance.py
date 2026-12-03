"""Segundo arranque: no abre otra ventana, trae al frente la que ya hay."""

from __future__ import annotations

import subprocess
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from jobhunter.ui.single_instance import SingleInstance, bring_to_front

SECOND_LAUNCH = """
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from jobhunter.ui.single_instance import SingleInstance

app = QCoreApplication([])
other = SingleInstance(Path(sys.argv[1]))
sys.exit(2 if other.acquire() else 0 if other.notify() else 1)
"""


def second_launch(path) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", SECOND_LAUNCH, str(path)])


def test_second_launch_activates_the_first(qtbot, tmp_path):
    first = SingleInstance(tmp_path)
    assert first.acquire()
    calls: list[bool] = []
    first.on_activate(lambda: calls.append(True))
    proc = second_launch(tmp_path)
    try:
        qtbot.waitUntil(lambda: proc.poll() is not None, timeout=30_000)
    finally:
        proc.kill()
        first.release()
    assert proc.returncode == 0
    assert calls == [True]


def test_request_before_the_window_exists_is_kept(qtbot, tmp_path):
    first = SingleInstance(tmp_path)
    assert first.acquire()
    proc = second_launch(tmp_path)
    try:
        qtbot.waitUntil(lambda: proc.poll() is not None, timeout=30_000)
        calls: list[bool] = []
        first.on_activate(lambda: calls.append(True))
    finally:
        proc.kill()
        first.release()
    assert calls == [True]


def test_released_lock_can_be_taken_again(qtbot, tmp_path):
    first = SingleInstance(tmp_path)
    assert first.acquire()
    first.release()
    second = SingleInstance(tmp_path)
    assert second.acquire()
    second.release()


def test_bring_to_front_restores_a_minimized_maximized_window(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.setWindowState(Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized)
    bring_to_front(window)
    assert window.isVisible()
    assert not window.windowState() & Qt.WindowState.WindowMinimized
    assert window.windowState() & Qt.WindowState.WindowMaximized
