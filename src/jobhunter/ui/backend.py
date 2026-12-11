"""Fachada de servicios para la interfaz: lo único que las vistas usan para leer y cambiar datos.

Solo delega en `jobhunter.services.*` (y `doctor`), con la sesión y la configuración ya
ligadas. No contiene lógica de negocio ni SQL. Los métodos marcados como «pesado» hacen E/S
lenta (LLM, red, Chromium) y la interfaz los ejecuta siempre en el `TaskRunner`; aceptan un
callback `progress(str)`. En los tests se sustituye por un doble.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import AppConfig, Paths, load_app_config
from jobhunter.llm.base import LLMClient
from jobhunter.services import digest as digest_service
from jobhunter.services import documents, jobs, learning, settings, tracking, workflow
from jobhunter.services.ranking import rate_job

Progress = Callable[[str], None]


class Backend:
    def __init__(
        self,
        sf: sessionmaker[Session],
        app_cfg: AppConfig,
        paths: Paths,
        llm_factory: Callable[[AppConfig], LLMClient | None] | None = None,
    ) -> None:
        self.sf = sf
        self.app_cfg = app_cfg
        self.paths = paths
        self._llm_factory = llm_factory

    # ------------------------------------------------------------------ infraestructura
    def llm(self) -> LLMClient | None:
        if self._llm_factory is not None:
            return self._llm_factory(self.app_cfg)
        from jobhunter.llm.factory import get_llm_client

        return get_llm_client(self.app_cfg, db_url=self.paths.db_url)

    def embedder(self) -> LLMClient | None:
        if self._llm_factory is not None:
            return self._llm_factory(self.app_cfg)
        from jobhunter.llm.factory import get_llm_client

        return get_llm_client(self.app_cfg, use_db_cache=False)

    def reload_config(self) -> AppConfig:
        self.app_cfg = load_app_config(self.paths.app_yaml)
        return self.app_cfg

    @property
    def stale_days(self) -> int:
        return self.app_cfg.tracking.stale_applied_days

    # ------------------------------------------------------------------ bandeja / detalle
    def inbox(self, f: tracking.InboxFilters) -> list[tracking.InboxRow]:
        return tracking.inbox(self.sf, f)

    def count_new_since(self, since: datetime | None) -> int:
        return tracking.count_new_since(self.sf, since)

    def nav_counts(self, max_age_days: int | None = None) -> tuple[int, int]:
        """Contadores del menú: ofertas sin revisar y candidaturas activas."""
        pending = tracking.inbox(
            self.sf, tracking.InboxFilters(states=["new"], max_age_days=max_age_days)
        )
        active = self.applications(
            ["interesting", "preparing", "ready", "applied", "interview", "offer"]
        )
        return len(pending), len(active)

    def sources(self) -> list[str]:
        """Fuentes del filtro de la bandeja: activadas, verificadas y con claves."""
        return jobs.filter_sources(self.app_cfg)

    def job_detail(self, job_id: int) -> tracking.JobDetail:
        return tracking.job_detail(self.sf, job_id)

    def set_state(self, job_id: int, state: str) -> str:
        return tracking.set_state(self.sf, job_id, state)

    def mark_viewed(self, job_id: int) -> bool:
        return tracking.mark_viewed(self.sf, job_id)

    def mark_preparing(self, job_id: int) -> str:
        return tracking.mark_preparing(self.sf, job_id)

    def can_mark_ready(self, job_id: int) -> tuple[bool, str]:
        return tracking.can_mark_ready(self.sf, job_id)

    def set_notes(self, job_id: int, notes: str) -> None:
        tracking.set_notes(self.sf, job_id, notes)

    def rate(self, job_id: int, value: str) -> None:
        rate_job(self.sf, job_id, value)

    def applications(self, states: list[str] | None = None) -> list[tracking.ApplicationRow]:
        return tracking.list_applications(self.sf, stale_days=self.stale_days, states=states)

    def digest(self, since: datetime | None = None) -> digest_service.Digest:
        return digest_service.build_digest(self.sf, since, stale_days=self.stale_days)

    # ------------------------------------------------------------------ documentos (pesado)
    def tailor_cv(self, job_id: int, *, mode: str | None, lang: str | None, instructions: str,
                  progress: Progress | None = None) -> Any:  # fmt: skip
        from jobhunter.services.cv_tailor import TailorRequest, tailor_job

        request = TailorRequest(mode=mode, lang=lang, instructions=instructions)
        return tailor_job(self.sf, job_id, request, app_cfg=self.app_cfg, llm=self.llm(),
                          progress=progress)  # fmt: skip

    def generate_letter(self, job_id: int, *, mode: str | None, lang: str | None, note: str,
                        progress: Progress | None = None) -> Any:  # fmt: skip
        from jobhunter.services.letter import LetterRequest, generate_letter_for_job

        request = LetterRequest(note=note, lang=lang, mode=mode)
        return generate_letter_for_job(self.sf, job_id, request, app_cfg=self.app_cfg,
                                       llm=self.llm(), progress=progress)  # fmt: skip

    def export_letter(self, job_id: int, progress: Progress | None = None) -> Any:
        from jobhunter.services.letter import export_letter

        if progress:
            progress("Exportando la carta (PDF y DOCX)…")
        return export_letter(self.sf, job_id, app_cfg=self.app_cfg)

    def export_manual_cv(self, editor: Any, edits: dict[str, str],
                         progress: Progress | None = None) -> Any:  # fmt: skip
        from jobhunter.services.cv_tailor import export_manual_cv

        if progress:
            progress("Generando el PDF del CV editado…")
        return export_manual_cv(self.sf, editor, edits, app_cfg=self.app_cfg)

    # ------------------------------------------------------------------ documentos (ligero)
    def output_files(self, job_id: int) -> documents.OutputFiles:
        return documents.output_files(job_id, self.paths.data_dir)

    def documented_jobs(self) -> list[tuple[int, str, bool, bool]]:
        """Ofertas con CV o carta generados: (id, «título — empresa», hay_cv, hay_carta), recientes primero."""
        out_dir = self.paths.data_dir / "output"
        rows: list[tuple[float, int, str, bool, bool]] = []
        if out_dir.is_dir():
            for d in out_dir.iterdir():
                if not (d.is_dir() and d.name.isdigit()):
                    continue
                cv, letter = (d / "cv.pdf"), (d / "letter.pdf")
                if not (cv.is_file() or letter.is_file()):
                    continue
                mtime = max(f.stat().st_mtime for f in (cv, letter) if f.is_file())
                jid = int(d.name)
                try:
                    det = self.job_detail(jid)
                    label = f"{det.title} — {det.company}"
                except Exception:  # noqa: BLE001  carpeta huérfana (oferta borrada)
                    label = "(oferta no encontrada)"
                rows.append((mtime, jid, label, cv.is_file(), letter.is_file()))
        rows.sort(reverse=True)
        return [(j, lbl, c, ltr) for _, j, lbl, c, ltr in rows]

    def reports(self, job_id: int) -> dict[str, dict[str, Any] | None]:
        return documents.load_reports(job_id, self.paths.data_dir)

    def cv_diff(self, job_id: int) -> str:
        return documents.read_diff(job_id, self.paths.data_dir)

    def open_cv_editor(self, job_id: int) -> Any:
        from jobhunter.services.cv_tailor import open_cv_editor

        return open_cv_editor(self.sf, job_id, app_cfg=self.app_cfg,
                              data_dir=self.paths.data_dir)  # fmt: skip

    def letter_text(self, job_id: int) -> str | None:
        from jobhunter.services.letter import read_letter_md

        return read_letter_md(job_id, data_dir=self.paths.data_dir)

    def save_letter_text(self, job_id: int, text: str) -> Path:
        from jobhunter.services.letter import save_letter_md

        return save_letter_md(job_id, text, data_dir=self.paths.data_dir)

    def letter_checker(self, job_id: int) -> Callable[[str], Any]:
        from jobhunter.services.letter import letter_checker

        return letter_checker(self.sf, job_id, app_cfg=self.app_cfg,
                              data_dir=self.paths.data_dir,
                              config_dir=self.paths.config_dir)  # fmt: skip

    # ------------------------------------------------------------------ fuentes
    def sources_overview(self) -> list[jobs.SourceRow]:
        return jobs.sources_overview(self.sf, self.app_cfg)

    def runs(self, limit: int = 50) -> list[jobs.RunRow]:
        return jobs.runs_overview(self.sf, limit)

    def fetchable_sources(self) -> list[str]:
        """Fuentes activadas que se pueden ejecutar una a una."""
        return jobs.enabled_fetch_sources(self.app_cfg)

    def search_now(self, progress: Progress | None = None,
                   only: list[str] | None = None) -> workflow.SearchReport:  # pesado
        return workflow.search_now(self.sf, self.app_cfg, llm=self.llm(),
                                   embedder=self.embedder(), only=only, progress=progress,
                                   data_dir=self.paths.data_dir)  # fmt: skip

    def process_pending(self, progress: Progress | None = None) -> workflow.SearchReport:  # pesado
        """Correo + análisis de todas las ofertas sin analizar + puntuación."""
        return workflow.process_pending(self.sf, self.app_cfg, llm=self.llm(),
                                        embedder=self.embedder(), progress=progress,
                                        data_dir=self.paths.data_dir)  # fmt: skip

    def housekeeping(self) -> dict[str, int]:
        """Ejecuciones colgadas → fallidas; ofertas de fuentes desactivadas → inactivas."""
        return jobs.housekeeping(self.sf, self.app_cfg)

    def check_completion(self, job_id: int, text: str, force: bool = False) -> jobs.CompleteResult:
        """Comprueba (sin guardar) si el texto copiado completa la oferta."""
        return jobs.complete_description(self.sf, self.app_cfg, job_id, text, force=force,
                                         dry_run=True)  # fmt: skip

    def complete_description(self, job_id: int, text: str, force: bool = False,
                             progress: Progress | None = None) -> workflow.CompletionReport:  # pesado
        return workflow.complete_and_analyze(self.sf, self.app_cfg, job_id, text, llm=self.llm(),
                                             embedder=self.embedder(), force=force,
                                             progress=progress)  # fmt: skip

    def discover_company(self, company: str, site: str = "",
                         progress: Progress | None = None) -> Any:  # pesado (red)
        from jobhunter.services.companies import discover_company

        return discover_company(self.app_cfg, company, site=site or None, progress=progress)

    def add_company(self, name: str, ats: str, slug: str) -> Any:
        from jobhunter.services.companies import add_company

        return add_company(name, ats, slug)

    def add_manual(self, *, url: str = "", text: str = "", title: str = "", company: str = "",
                   progress: Progress | None = None) -> jobs.ManualAddResult:  # pesado (red)
        if progress:
            progress("Añadiendo la oferta…")
        res = jobs.add_manual_job(self.sf, self.app_cfg, url=url or None, text=text or None,
                                  title=title or None, company=company or None)  # fmt: skip
        if progress:
            progress("Puntuando…")
        workflow.rerank(self.sf, self.app_cfg, embedder=None)
        return res

    # ------------------------------------------------------------------ pesos del ranking
    def weights_info(self) -> dict[str, Any]:
        """Pesos de la config, aprendidos (si hay) y valoraciones utilizables."""
        likes, dislikes = learning.rating_counts(self.sf)
        return {
            "base": self.app_cfg.matching.weights.model_dump(),
            "learned": learning.load_learned_weights(),
            "enabled": self.app_cfg.matching.use_learned_weights,
            "likes": likes, "dislikes": dislikes,
            "min_ratings": learning.MIN_RATINGS, "min_per_class": learning.MIN_PER_CLASS,
        }  # fmt: skip

    def train_weights(self, progress: Progress | None = None) -> Any:  # pesado (re-puntúa)
        if progress:
            progress("Entrenando con tus valoraciones…")
        lw = learning.train_weights(self.sf, self.app_cfg)
        workflow.rerank(self.sf, self.app_cfg, embedder=self.embedder(), progress=progress)
        return lw

    def reset_weights(self, progress: Progress | None = None) -> bool:  # pesado (re-puntúa)
        had = learning.reset_weights()
        workflow.rerank(self.sf, self.app_cfg, embedder=self.embedder(), progress=progress)
        return had

    # ------------------------------------------------------------------ ajustes
    def run_doctor(self, progress: Progress | None = None) -> list[Any]:  # pesado
        from jobhunter.doctor import DoctorContext, run_checks

        ctx = DoctorContext(paths=self.paths)

        def on_result(r: Any) -> None:
            if progress:
                progress(f"{r.name}: {r.status.value}")

        return run_checks(ctx, on_result=on_result)

    def list_models(self, progress: Progress | None = None) -> list[settings.ModelInfo]:
        return settings.list_models(self.app_cfg)

    def set_generation_model(self, name: str) -> AppConfig:
        self.app_cfg = settings.set_generation_model(name, path=self.paths.app_yaml)
        return self.app_cfg

    def profile_text(self) -> str:
        return settings.read_profile_text(self.paths.profile_yaml)

    def check_profile_text(self, text: str) -> Any:
        return settings.check_profile_text(text)

    def save_profile_text(self, text: str) -> Any:
        return settings.save_profile_text(text, path=self.paths.profile_yaml)

    def load_profile(self) -> Any:
        from jobhunter.config import ProfileConfig, load_profile

        if not self.paths.profile_yaml.is_file():
            return ProfileConfig()
        return load_profile(self.paths.profile_yaml)

    def save_profile_data(self, data: dict[str, Any]) -> Any:
        return settings.save_profile_data(data, path=self.paths.profile_yaml)
