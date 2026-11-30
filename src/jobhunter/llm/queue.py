"""Cola de trabajos LLM con un único worker (la GPU es un recurso único).

Los trabajos son funciones síncronas (las llamadas al cliente LLM) que se ejecutan de una en
una en un hilo (`asyncio.to_thread`) para no bloquear el event loop de la web. El estado de
cada trabajo es consultable (`get`, `list_jobs`). Vive en memoria: si el proceso se reinicia,
los trabajos pendientes se pierden (los resultados útiles ya se guardan en BD/caché).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from jobhunter.log import get_logger

log = get_logger("llm.queue")


class JobState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class LLMJob:
    id: str
    name: str
    fn: Callable[..., Any] = field(repr=False)
    args: tuple[Any, ...] = field(default=(), repr=False)
    kwargs: dict[str, Any] = field(default_factory=dict, repr=False)
    state: JobState = JobState.PENDING
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    result: Any = field(default=None, repr=False)
    error: str | None = None

    def status(self) -> dict[str, Any]:
        """Vista serializable para la web (sin el resultado)."""
        return {
            "id": self.id,
            "name": self.name,
            "state": self.state.value,
            "created_at": self.created_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "error": self.error,
        }


class LLMJobQueue:
    def __init__(self, max_history: int = 200) -> None:
        self._queue: asyncio.Queue[str] | None = None
        self._jobs: dict[str, LLMJob] = {}
        self._worker: asyncio.Task[None] | None = None
        self._done_events: dict[str, asyncio.Event] = {}
        self.max_history = max_history

    @property
    def running(self) -> bool:
        return self._worker is not None and not self._worker.done()

    async def start(self) -> None:
        if self.running:
            return
        self._queue = asyncio.Queue()
        for job in self._jobs.values():  # reencolar pendientes si se reinicia el worker
            if job.state is JobState.PENDING:
                self._queue.put_nowait(job.id)
        self._worker = asyncio.create_task(self._run(), name="llm-worker")

    async def stop(self) -> None:
        if self._worker is None:
            return
        self._worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._worker
        self._worker = None

    def submit(self, name: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
        job = LLMJob(id=uuid.uuid4().hex[:12], name=name, fn=fn, args=args, kwargs=kwargs)
        self._jobs[job.id] = job
        self._done_events[job.id] = asyncio.Event()
        if self._queue is not None:
            self._queue.put_nowait(job.id)
        self._trim()
        log.info("llm_job_submitted", job_id=job.id, job_name=name)
        return job.id

    def get(self, job_id: str) -> LLMJob | None:
        return self._jobs.get(job_id)

    def list_jobs(self) -> list[LLMJob]:
        return sorted(self._jobs.values(), key=lambda j: j.created_at)

    def pending_count(self) -> int:
        return sum(j.state is JobState.PENDING for j in self._jobs.values())

    def cancel(self, job_id: str) -> bool:
        """Cancela un trabajo pendiente. Uno en ejecución no se puede interrumpir."""
        job = self._jobs.get(job_id)
        if job is None or job.state is not JobState.PENDING:
            return False
        job.state = JobState.CANCELLED
        job.finished_at = datetime.now(UTC)
        self._done_events[job_id].set()
        return True

    async def wait(self, job_id: str, timeout: float | None = None) -> LLMJob:
        await asyncio.wait_for(self._done_events[job_id].wait(), timeout)
        return self._jobs[job_id]

    async def _run(self) -> None:
        assert self._queue is not None
        while True:
            job_id = await self._queue.get()
            job = self._jobs.get(job_id)
            if job is None or job.state is not JobState.PENDING:
                continue
            job.state = JobState.RUNNING
            job.started_at = datetime.now(UTC)
            try:
                job.result = await asyncio.to_thread(job.fn, *job.args, **job.kwargs)
                job.state = JobState.DONE
            except asyncio.CancelledError:
                job.state = JobState.FAILED
                job.error = "worker detenido"
                job.finished_at = datetime.now(UTC)
                self._done_events[job.id].set()
                raise
            except Exception as exc:  # noqa: BLE001
                job.state = JobState.FAILED
                job.error = f"{type(exc).__name__}: {exc}"
                log.warning("llm_job_failed", job_id=job.id, error_type=type(exc).__name__)
            job.finished_at = datetime.now(UTC)
            self._done_events[job.id].set()

    def _trim(self) -> None:
        finished = [
            j for j in self.list_jobs()
            if j.state in (JobState.DONE, JobState.FAILED, JobState.CANCELLED)
        ]  # fmt: skip
        excess = len(self._jobs) - self.max_history
        for j in finished[: max(0, excess)]:
            self._jobs.pop(j.id, None)
            self._done_events.pop(j.id, None)
