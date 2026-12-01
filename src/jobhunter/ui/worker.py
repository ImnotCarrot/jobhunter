"""Worker secuencial único para tareas pesadas (LLM, red, Chromium): la GPU es un recurso único.

`TaskRunner` encola funciones `fn(progress) -> resultado` en un `QThreadPool` con
`maxThreadCount=1`: se ejecutan de una en una, en orden, fuera del hilo de la interfaz. El
progreso, el resultado y los errores vuelven al hilo principal por señales (conexión en cola
automática, porque `TaskSignals` vive en el hilo principal). Las tareas pendientes se pueden
cancelar; la que está en marcha no (una llamada a Ollama no se interrumpe a medias).
"""

from __future__ import annotations

import itertools
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from jobhunter.log import get_logger

log = get_logger("ui.worker")

Progress = Callable[[str], None]
TaskFn = Callable[[Progress], Any]


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


STATE_LABELS = {
    TaskState.PENDING: "En cola",
    TaskState.RUNNING: "En marcha",
    TaskState.DONE: "Hecha",
    TaskState.FAILED: "Error",
    TaskState.CANCELLED: "Cancelada",
}


@dataclass
class TaskInfo:
    id: int
    name: str
    state: TaskState = TaskState.PENDING
    message: str = ""
    error: str | None = None
    created_at: datetime = field(default_factory=datetime.now)
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskSignals(QObject):
    started = Signal()
    progress = Signal(str)
    finished = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, info: TaskInfo, fn: TaskFn) -> None:
        super().__init__()
        self.setAutoDelete(False)  # Python conserva la referencia (cancelación segura)
        self.info = info
        self.fn = fn
        self.signals = TaskSignals()

    def run(self) -> None:  # hilo del pool
        self.signals.started.emit()
        try:
            result = self.fn(self.signals.progress.emit)
        except Exception as exc:  # noqa: BLE001  cualquier fallo vuelve a la UI como mensaje
            log.warning("task failed", task=self.info.name, error=type(exc).__name__)
            log.debug("task traceback", tb=traceback.format_exc())
            self.signals.failed.emit(str(exc) or type(exc).__name__)
            return
        self.signals.finished.emit(result)


class _Relay(QObject):
    """Receptor en el hilo de la UI: garantiza que los slots no corren en el hilo del pool."""

    def __init__(self, runner: TaskRunner, task: _Task, on_done, on_error) -> None:  # noqa: ANN001
        super().__init__(runner)
        self.runner, self.task, self.on_done, self.on_error = runner, task, on_done, on_error

    @Slot()
    def started(self) -> None:
        self.runner._on_started(self.task)

    @Slot(str)
    def progress(self, msg: str) -> None:
        self.runner._on_progress(self.task, msg)

    @Slot(object)
    def finished(self, result: object) -> None:
        self.runner._on_finished(self.task, result, self.on_done)

    @Slot(str)
    def failed(self, err: str) -> None:
        self.runner._on_failed(self.task, err, self.on_error)


class TaskRunner(QObject):
    """Cola de un solo hilo con estado consultable para el panel de tareas."""

    queueChanged = Signal()
    taskStarted = Signal(object)  # TaskInfo
    taskProgress = Signal(object, str)  # TaskInfo, mensaje
    taskFinished = Signal(object)  # TaskInfo (done | failed | cancelled)

    def __init__(self, parent: QObject | None = None, max_history: int = 50) -> None:
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._ids = itertools.count(1)
        self._tasks: dict[int, _Task] = {}
        self._history: list[TaskInfo] = []
        self._max_history = max_history

    # ------------------------------------------------------------------ API
    def submit(
        self,
        name: str,
        fn: TaskFn,
        *,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> TaskInfo:
        info = TaskInfo(next(self._ids), name)
        task = _Task(info, fn)
        relay = _Relay(self, task, on_done, on_error)
        sig = task.signals
        sig.started.connect(relay.started)
        sig.progress.connect(relay.progress)
        sig.finished.connect(relay.finished)
        sig.failed.connect(relay.failed)
        task.relay = relay  # type: ignore[attr-defined]
        self._tasks[info.id] = task
        self._history.append(info)
        self._trim()
        self.pool.start(task)
        self.queueChanged.emit()
        return info

    def cancel(self, task_id: int) -> bool:
        task = self._tasks.get(task_id)
        if task is None or task.info.state != TaskState.PENDING:
            return False
        if not self.pool.tryTake(task):
            return False
        task.info.state = TaskState.CANCELLED
        task.info.finished_at = datetime.now()
        self._tasks.pop(task_id, None)
        relay = getattr(task, "relay", None)
        if relay is not None:
            relay.deleteLater()
        self.taskFinished.emit(task.info)
        self.queueChanged.emit()
        return True

    def tasks(self) -> list[TaskInfo]:
        return list(self._history)

    def active(self) -> list[TaskInfo]:
        return [t for t in self._history if t.state in (TaskState.PENDING, TaskState.RUNNING)]

    @property
    def busy(self) -> bool:
        return bool(self.active())

    def wait(self, msecs: int = -1) -> bool:
        """Espera a que termine la cola (tests y cierre de la ventana)."""
        return self.pool.waitForDone(msecs)

    # ------------------------------------------------------------------ slots (hilo UI)
    def _on_started(self, task: _Task) -> None:
        task.info.state = TaskState.RUNNING
        task.info.started_at = datetime.now()
        self.taskStarted.emit(task.info)
        self.queueChanged.emit()

    def _on_progress(self, task: _Task, msg: str) -> None:
        task.info.message = msg
        self.taskProgress.emit(task.info, msg)

    def _finish(self, task: _Task, state: TaskState) -> None:
        task.info.state = state
        task.info.finished_at = datetime.now()
        self._tasks.pop(task.info.id, None)
        relay = getattr(task, "relay", None)
        if relay is not None:
            relay.deleteLater()
        self.taskFinished.emit(task.info)
        self.queueChanged.emit()

    def _on_finished(self, task: _Task, result: Any, cb: Callable[[Any], None] | None) -> None:
        self._finish(task, TaskState.DONE)
        if cb:
            cb(result)

    def _on_failed(self, task: _Task, err: str, cb: Callable[[str], None] | None) -> None:
        task.info.error = err
        task.info.message = err
        self._finish(task, TaskState.FAILED)
        if cb:
            cb(err)

    def _trim(self) -> None:
        done = [t for t in self._history if t.state not in (TaskState.PENDING, TaskState.RUNNING)]
        while len(self._history) > self._max_history and done:
            self._history.remove(done.pop(0))
