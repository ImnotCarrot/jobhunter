"""Acciones compartidas por varias vistas: encolar CV, carta, exportaciones."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from jobhunter.ui.common import AppContext


def generate_cv(ctx: AppContext, job_id: int, mode: str | None, lang: str | None, hint: str) -> None:
    ctx.backend.mark_preparing(job_id)
    ctx.bus.jobsChanged.emit()

    def task(progress: Any) -> Any:
        return ctx.backend.tailor_cv(job_id, mode=mode, lang=lang, instructions=hint,
                                     progress=progress)  # fmt: skip

    def done(out: Any) -> None:
        if out.exported:
            ctx.bus.message.emit(f"CV de #{job_id} generado (v{out.version})", 6000)
        else:
            ctx.bus.message.emit(
                f"CV de #{job_id} bloqueado por el validador ({len(out.report.errors)} "
                "error(es)); mira Documentos", 9000)  # fmt: skip
        ctx.bus.documentsChanged.emit(job_id)
        ctx.bus.jobsChanged.emit()

    ctx.run(f"CV · #{job_id}", task, on_done=done)
    ctx.bus.message.emit(f"CV de #{job_id} en cola…", 3000)


def complete_description(ctx: AppContext, job_id: int, text: str, force: bool = False,
                         on_finish: Callable[[], None] | None = None) -> None:  # fmt: skip
    def task(progress: Any) -> Any:
        return ctx.backend.complete_description(job_id, text, force=force, progress=progress)

    def finish() -> None:
        if on_finish:
            on_finish()

    def failed(err: str) -> None:
        finish()
        ctx.bus.message.emit(f"✗ Oferta completa · #{job_id}: {err}", 8000)

    def done(rep: Any) -> None:
        finish()
        msg = f"#{job_id}: descripción completa guardada ({rep.result.chars_after} caracteres)"
        if rep.notes:
            msg += f" · {rep.notes[0]}"
        ctx.bus.message.emit(msg, 8000)
        ctx.bus.documentsChanged.emit(job_id)  # recarga la ficha si está abierta
        ctx.bus.jobsChanged.emit()

    ctx.run(f"Oferta completa · #{job_id}", task, on_done=done, on_error=failed)


def generate_letter(
    ctx: AppContext, job_id: int, mode: str | None, lang: str | None, hint: str
) -> None:
    ctx.backend.mark_preparing(job_id)
    ctx.bus.jobsChanged.emit()

    def task(progress: Any) -> Any:
        return ctx.backend.generate_letter(job_id, mode=mode, lang=lang, note=hint,
                                           progress=progress)  # fmt: skip

    def done(out: Any) -> None:
        if out.exported:
            ctx.bus.message.emit(f"Carta de #{job_id} generada (v{out.version})", 6000)
        else:
            ctx.bus.message.emit(
                f"Carta de #{job_id} bloqueada por el validador ({len(out.report.errors)} "
                "error(es)); edítala en Documentos", 9000)  # fmt: skip
        ctx.bus.documentsChanged.emit(job_id)
        ctx.bus.jobsChanged.emit()

    ctx.run(f"Carta · #{job_id}", task, on_done=done)
    ctx.bus.message.emit(f"Carta de #{job_id} en cola…", 3000)
