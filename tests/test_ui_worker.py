"""Worker Qt: una tarea cada vez, en orden, sin bloquear el hilo de la interfaz."""

import threading
import time

import pytest
from PySide6.QtCore import QTimer

from jobhunter.ui.worker import TaskRunner, TaskState


@pytest.fixture
def runner(qtbot):
    r = TaskRunner()
    yield r
    r.wait(5000)


def test_pool_has_single_thread(runner) -> None:
    assert runner.pool.maxThreadCount() == 1


def test_tasks_run_sequentially_in_order_with_progress(qtbot, runner) -> None:
    log: list[str] = []
    active = {"n": 0, "max": 0}
    lock = threading.Lock()
    messages: list[str] = []
    results: list[str] = []

    def make(name: str):
        def fn(progress):
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            progress(f"{name} paso 1")
            time.sleep(0.05)
            progress(f"{name} paso 2")
            log.append(name)
            with lock:
                active["n"] -= 1
            return name

        return fn

    runner.taskProgress.connect(lambda info, msg: messages.append(msg))
    for n in ("a", "b", "c"):
        runner.submit(n, make(n), on_done=results.append)
    assert runner.busy
    qtbot.waitUntil(lambda: not runner.busy, timeout=5000)
    assert log == ["a", "b", "c"] and results == ["a", "b", "c"]
    assert active["max"] == 1  # nunca dos a la vez
    assert messages == ["a paso 1", "a paso 2", "b paso 1", "b paso 2", "c paso 1", "c paso 2"]
    assert [t.state for t in runner.tasks()] == [TaskState.DONE] * 3


def test_failure_is_reported_and_queue_continues(qtbot, runner) -> None:
    errors: list[str] = []
    done: list[str] = []

    def boom(progress):
        raise RuntimeError("Ollama caído")

    runner.submit("malo", boom, on_error=errors.append)
    runner.submit("bueno", lambda p: "ok", on_done=done.append)
    qtbot.waitUntil(lambda: not runner.busy, timeout=5000)
    assert errors == ["Ollama caído"] and done == ["ok"]
    states = {t.name: t.state for t in runner.tasks()}
    assert states == {"malo": TaskState.FAILED, "bueno": TaskState.DONE}


def test_callbacks_run_in_ui_thread(qtbot, runner) -> None:
    seen: dict[str, int] = {}
    main = threading.get_ident()

    def fn(progress):
        seen["worker"] = threading.get_ident()
        progress("x")

    runner.taskProgress.connect(lambda *_: seen.__setitem__("progress", threading.get_ident()))
    runner.submit("t", fn, on_done=lambda r: seen.__setitem__("done", threading.get_ident()))
    qtbot.waitUntil(lambda: "done" in seen, timeout=5000)
    assert seen["worker"] != main
    assert seen["progress"] == main and seen["done"] == main


def test_ui_thread_not_blocked_while_task_runs(qtbot, runner) -> None:
    ticks = {"n": 0}
    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.__setitem__("n", ticks["n"] + 1))
    timer.start()
    runner.submit("lenta", lambda p: time.sleep(0.4))
    qtbot.waitUntil(lambda: not runner.busy, timeout=5000)
    timer.stop()
    assert ticks["n"] >= 10  # el bucle de eventos siguió vivo durante la tarea


def test_cancel_only_pending_tasks(qtbot, runner) -> None:
    started = threading.Event()
    release = threading.Event()
    ran: list[str] = []

    def first(progress):
        started.set()
        release.wait(5)
        ran.append("first")

    t1 = runner.submit("first", first)
    t2 = runner.submit("second", lambda p: ran.append("second"))
    assert started.wait(5)
    qtbot.waitUntil(lambda: t1.state == TaskState.RUNNING, timeout=2000)
    assert not runner.cancel(t1.id)  # la que corre no se cancela
    assert runner.cancel(t2.id)
    release.set()
    qtbot.waitUntil(lambda: not runner.busy, timeout=5000)
    assert ran == ["first"] and t2.state == TaskState.CANCELLED
