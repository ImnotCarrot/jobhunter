"""Flujos «Analizar pendientes» y reentrenamiento automático de los pesos (2026-12-07)."""

from __future__ import annotations

import random
from types import SimpleNamespace

from conftest import patch_cli
from typer.testing import CliRunner

from jobhunter import cli
from jobhunter.config import AppConfig, MailAlertsConfig, MatchingConfig
from jobhunter.db.base import utcnow
from jobhunter.db.models import Job, UserFeedback
from jobhunter.services import workflow
from jobhunter.services.learning import FEATURES, load_learned_weights


def _stub(monkeypatch, calls: dict) -> None:
    def analyze(sf, llm, ctx, *, limit=None, progress=None, **kw):
        calls["limit"] = limit
        return SimpleNamespace(analyzed=7, errors=[])

    monkeypatch.setattr(workflow, "analyze_jobs", analyze)
    monkeypatch.setattr(workflow, "load_profile_data", lambda: object())
    monkeypatch.setattr(workflow, "build_match_context", lambda *a: object())
    monkeypatch.setattr(workflow, "rerank", lambda *a, **k: (
        calls.setdefault("ranked", True), SimpleNamespace(scored=40, embed_note=None))[-1])


def test_process_pending_imports_mail_and_analyzes_everything(sqlite_sessionmaker, monkeypatch):
    calls: dict = {}
    _stub(monkeypatch, calls)
    monkeypatch.setattr("jobhunter.services.mail_alerts.import_alerts",
                        lambda sf, cfg: SimpleNamespace(new=3))
    cfg = AppConfig(mail_alerts=MailAlertsConfig(enabled=True))
    rep = workflow.process_pending(sqlite_sessionmaker, cfg, llm=object())
    assert (rep.mail_new, rep.analyzed, rep.scored) == (3, 7, 40)
    assert calls["limit"] > cfg.matching.top_n_for_llm_analysis  # sin el tope por búsqueda
    assert calls["ranked"]


def test_process_pending_without_llm_or_mail_still_ranks(sqlite_sessionmaker, monkeypatch):
    calls: dict = {}
    _stub(monkeypatch, calls)
    rep = workflow.process_pending(sqlite_sessionmaker, AppConfig(), llm=None)
    assert "limit" not in calls and calls["ranked"] and rep.mail_new == 0
    assert "Sin LLM" in rep.notes[0]


def _rate(sf, n: int, seed: int = 1) -> None:
    rnd = random.Random(seed)
    with sf() as s:
        for i in range(n):
            comps = {k: rnd.random() for k in FEATURES}
            s.add(Job(source="manual", external_id=f"{seed}-{i}", url=f"https://x/{seed}/{i}",
                      title="Dev", company="Co", first_seen_at=utcnow(), score=50.0,
                      user_feedback=(UserFeedback.LIKE if comps["location"] > 0.5
                                     else UserFeedback.DISLIKE),
                      score_breakdown={"excluded": [], "components": {
                          k: {"value": v, "weight": 0.1, "text": ""} for k, v in comps.items()}}))
        s.commit()


def test_retrain_only_with_new_ratings(sqlite_sessionmaker, tmp_path):
    sf, cfg = sqlite_sessionmaker, AppConfig()
    assert workflow.maybe_retrain(sf, cfg, None) is None  # sin carpeta explícita: nunca
    _rate(sf, 4)
    assert workflow.maybe_retrain(sf, cfg, tmp_path) is None  # pocas: se queda como está
    _rate(sf, 40, seed=2)
    assert "reentrenados con 44" in workflow.maybe_retrain(sf, cfg, tmp_path)
    assert load_learned_weights(tmp_path).n == 44
    assert workflow.maybe_retrain(sf, cfg, tmp_path) is None  # nada nuevo
    off = AppConfig(matching=MatchingConfig(use_learned_weights=False))
    _rate(sf, 5, seed=3)
    assert workflow.maybe_retrain(sf, off, tmp_path) is None


def test_cli_pending_and_search(monkeypatch) -> None:
    seen: list[str] = []

    def flow(name):
        def run(sf, cfg, *, llm, embedder, progress, data_dir):
            seen.append(name)
            progress("Analizando 1/1: Dev")
            return SimpleNamespace(new=5, mail_new=2, analyzed=7, scored=40, failed=["jooble"],
                                   notes=["nota"])
        return run

    patch_cli(monkeypatch, "load_app_or_exit", lambda: AppConfig())
    patch_cli(monkeypatch, "db_or_exit", lambda: None)
    monkeypatch.setattr("jobhunter.llm.factory.get_llm_client", lambda *a, **k: None)
    monkeypatch.setattr(workflow, "process_pending", flow("pending"))
    monkeypatch.setattr(workflow, "search_now", flow("search"))
    r = CliRunner().invoke(cli.app, ["jobs", "pending"])
    assert r.exit_code == 0, r.output
    assert "2 nueva(s) del correo · 7 analizada(s) · 40 puntuada(s)" in r.output
    r = CliRunner().invoke(cli.app, ["jobs", "search"])
    assert r.exit_code == 0, r.output
    assert "5 nueva(s) de las fuentes" in r.output and "jooble" in r.output
    assert seen == ["pending", "search"]
