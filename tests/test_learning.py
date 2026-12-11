"""Pesos aprendidos del feedback: modelo, entrenamiento, aplicación y restablecimiento."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

import pytest

from jobhunter.config import AppConfig, MatchingConfig
from jobhunter.db.base import utcnow
from jobhunter.db.migrate import upgrade_head
from jobhunter.db.models import Job, UserFeedback
from jobhunter.db.session import make_engine, make_sessionmaker
from jobhunter.services import learning
from jobhunter.services.learning import FEATURES, LearningError

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def sf(tmp_path):
    url = f"sqlite:///{(tmp_path / 'jh.db').as_posix()}"
    upgrade_head(url, ROOT)
    return make_sessionmaker(make_engine(url))


def _rated(s, n: int, comps: dict[str, float | None], like: bool, excluded: bool = False) -> None:
    s.add(Job(
        source="manual", external_id=str(n), url=f"https://x/{n}", title=f"Dev {n}", company="Co",
        first_seen_at=utcnow(), last_seen_at=utcnow(), score=50.0,
        user_feedback=UserFeedback.LIKE if like else UserFeedback.DISLIKE,
        score_breakdown={"excluded": ["x"] if excluded else [], "components": {
            k: {"value": v, "weight": 0.1, "text": ""} for k, v in comps.items()}},
    ))


def _synthetic(s, n: int, signal: str = "location", seed: int = 1) -> None:
    """`signal` decide el like; el resto de factores es ruido."""
    rnd = random.Random(seed)
    for i in range(n):
        comps = {k: rnd.random() for k in FEATURES}
        _rated(s, i, comps, comps[signal] > 0.5)


BASE = {"skills": 0.4, "seniority": 0.3, "location": 0.2, "language": 0.1}


def test_feature_gaps_compare_liked_and_disliked_means():
    liked = {"skills": 0.9, "seniority": 0.5, "location": None, "language": 1.0}
    disliked = {"skills": 0.3, "seniority": 0.5, "location": 0.4, "language": 1.0}
    gaps = learning.feature_gaps([liked, disliked], [1, 0])
    assert gaps["skills"] == pytest.approx(0.6)
    assert gaps["seniority"] == 0 and gaps["language"] == 0
    assert gaps["location"] == 0  # sin valores en «me gusta»: no se sabe


def test_adjust_weights_follows_the_gaps_and_sums_one():
    gaps = {"skills": 0.0, "seniority": 0.0, "location": 0.5, "language": -1.0}
    w = learning.adjust_weights(BASE, gaps, n=1000)
    assert math.isclose(sum(w.values()), 1.0)
    assert w["location"] > BASE["location"] * 1.5  # sube
    assert w["language"] == pytest.approx(learning.MIN_WEIGHT / sum(
        max(BASE[k] * (1 + 2 * gaps[k] * 1000 / 1010), learning.MIN_WEIGHT) for k in BASE))
    assert w["skills"] < BASE["skills"]  # baja al repartir


def test_few_ratings_barely_move_the_weights():
    gaps = {"skills": 0.0, "seniority": 0.0, "location": 0.5, "language": 0.0}
    w = learning.adjust_weights(BASE, gaps, n=1)
    assert max(abs(w[k] - BASE[k]) for k in BASE) < 0.02


def test_train_raises_with_few_ratings(sf, tmp_path):
    with sf() as s:
        _synthetic(s, 6)
        s.commit()
    with pytest.raises(LearningError, match="Hacen falta"):
        learning.train_weights(sf, AppConfig(), data_dir=tmp_path)
    assert learning.load_learned_weights(tmp_path) is None


def test_train_needs_both_classes(sf, tmp_path):
    with sf() as s:
        for i in range(12):
            _rated(s, i, dict.fromkeys(FEATURES, 0.5), True)
        s.commit()
    with pytest.raises(LearningError):
        learning.train_weights(sf, AppConfig(), data_dir=tmp_path)


def test_train_saves_weights_that_favour_the_signal(sf, tmp_path):
    with sf() as s:
        _synthetic(s, 80, "location")
        _rated(s, 999, dict.fromkeys(FEATURES, 0.5), True, excluded=True)  # se ignora
        s.commit()
    cfg = AppConfig()
    lw = learning.train_weights(sf, cfg, data_dir=tmp_path)
    assert lw.n == 80 and math.isclose(sum(lw.weights.values()), 1.0)
    assert lw.weights["location"] > cfg.matching.weights.location * 1.5
    assert lw.gaps["location"] > 0.4 and abs(lw.gaps["skills"]) < 0.2
    examples, labels = learning.collect_examples(sf)
    before = learning.accuracy(examples, labels, lw.base)
    assert lw.accuracy > before  # la nueva nota separa mejor lo que me gusta
    back = learning.load_learned_weights(tmp_path)
    assert back is not None and back.weights == pytest.approx(lw.weights)


def test_apply_and_reset(sf, tmp_path):
    with sf() as s:
        _synthetic(s, 60, "skills")
        s.commit()
    cfg = AppConfig()
    assert learning.apply_learned(cfg.matching, tmp_path) is cfg.matching  # sin fichero
    lw = learning.train_weights(sf, cfg, data_dir=tmp_path)
    applied = learning.apply_learned(cfg.matching, tmp_path)
    assert applied.weights.skills == pytest.approx(lw.weights["skills"])
    assert cfg.matching.weights.skills == 0.47  # la config no se toca
    off = MatchingConfig(use_learned_weights=False)
    assert learning.apply_learned(off, tmp_path) is off
    assert learning.reset_weights(tmp_path) is True
    assert learning.reset_weights(tmp_path) is False
    assert learning.apply_learned(cfg.matching, tmp_path) is cfg.matching


def test_corrupt_file_is_ignored(tmp_path):
    (tmp_path / learning.FILE_NAME).write_text('{"weights": {"skills": 5}}', encoding="utf-8")
    assert learning.load_learned_weights(tmp_path) is None


def test_default_data_dir_is_used_when_none(monkeypatch, tmp_path):
    """`apply_learned` sin data_dir lee el fichero de la carpeta data del proyecto."""
    (tmp_path / learning.FILE_NAME).write_text(learning_json(), encoding="utf-8")
    monkeypatch.setattr(learning, "get_paths", lambda: type("P", (), {"data_dir": tmp_path})())
    assert learning.apply_learned(AppConfig().matching).weights.location == pytest.approx(0.6)


def test_old_format_is_ignored(tmp_path):
    old = json.loads(learning_json())
    old["version"] = 1
    (tmp_path / learning.FILE_NAME).write_text(json.dumps(old), encoding="utf-8")
    assert learning.load_learned_weights(tmp_path) is None


def learning_json() -> str:
    w = {"skills": 0.2, "seniority": 0.1, "location": 0.6, "language": 0.1}
    return json.dumps({"version": 2, "trained_at": "2026-12-01T00:00:00+00:00", "n": 20,
                       "likes": 10, "dislikes": 10, "accuracy": 0.9, "base": w, "weights": w,
                       "gaps": dict.fromkeys(w, 0.0)})
