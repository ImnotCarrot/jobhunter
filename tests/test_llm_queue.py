import asyncio
import threading
import time

import pytest

from jobhunter.llm.queue import JobState, LLMJobQueue


async def test_jobs_run_serially_in_order() -> None:
    q = LLMJobQueue()
    await q.start()
    active = 0
    max_active = 0
    order: list[int] = []
    lock = threading.Lock()

    def work(i: int) -> int:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.02)
        order.append(i)
        with lock:
            active -= 1
        return i * 10

    ids = [q.submit(f"job{i}", work, i) for i in range(4)]
    jobs = [await q.wait(j, timeout=5) for j in ids]
    await q.stop()
    assert max_active == 1
    assert order == [0, 1, 2, 3]
    assert [j.result for j in jobs] == [0, 10, 20, 30]
    assert all(j.state is JobState.DONE and j.finished_at for j in jobs)


async def test_failure_is_captured() -> None:
    q = LLMJobQueue()
    await q.start()

    def boom() -> None:
        raise ValueError("fallo")

    job = await q.wait(q.submit("boom", boom), timeout=5)
    ok = await q.wait(q.submit("ok", lambda: 1), timeout=5)
    await q.stop()
    assert job.state is JobState.FAILED and job.error == "ValueError: fallo"
    assert ok.state is JobState.DONE  # el worker sigue vivo tras un fallo


async def test_cancel_pending_and_status() -> None:
    q = LLMJobQueue()
    gate = threading.Event()
    await q.start()
    first = q.submit("lento", gate.wait, 5)
    second = q.submit("pendiente", lambda: "no")
    await asyncio.sleep(0.05)
    assert q.get(first).state is JobState.RUNNING
    assert q.pending_count() == 1
    assert q.cancel(second) is True
    assert q.cancel(first) is False  # en ejecución: no se puede
    gate.set()
    await q.wait(first, timeout=5)
    await asyncio.sleep(0.05)
    await q.stop()
    assert q.get(second).state is JobState.CANCELLED
    assert q.get(second).result is None
    status = q.get(first).status()
    assert status["state"] == "done" and status["name"] == "lento"
    assert [j.name for j in q.list_jobs()] == ["lento", "pendiente"]


async def test_jobs_submitted_before_start_run_after_start() -> None:
    q = LLMJobQueue()
    job_id = q.submit("antes", lambda: 42)
    assert q.get(job_id).state is JobState.PENDING
    await q.start()
    job = await q.wait(job_id, timeout=5)
    await q.stop()
    assert job.result == 42


def test_unknown_job() -> None:
    q = LLMJobQueue()
    assert q.get("nope") is None
    assert q.cancel("nope") is False


@pytest.mark.parametrize("n", [3])
async def test_history_is_trimmed(n: int) -> None:
    q = LLMJobQueue(max_history=n)
    await q.start()
    for i in range(6):
        await q.wait(q.submit(f"j{i}", lambda: None), timeout=5)
    await q.stop()
    assert len(q.list_jobs()) <= n + 1
