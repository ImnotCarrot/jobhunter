"""Pesos aprendidos del feedback: modelo, entrenamiento, aplicación y restablecimiento."""

from __future__ import annotations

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
        comps["salary"] = None  # nunca hay dato
        _rated(s, i, comps, comps[signal] > 0.5)


def test_fit_logistic_moves_toward_the_informative_feature():
    rnd = random.Random(0)
    rows = [[rnd.random() for _ in range(3)] for _ in range(200)]
    labels = [int(r[2] > 0.5) for r in rows]
    prior = [1.0, 1.0, 1.0]
    coef, _ = learning.fit_logistic(rows, labels, prior)
    assert coef[2] > 3 * max(abs(coef[0]), abs(coef[1])) and coef[2] > prior[2]


def test_prior_dominates_with_few_examples():
    rows, labels = [[0.9, 0.1], [0.1, 0.9]], [1, 0]
    prior = [1.0, 1.0]
    coef, _ = learning.fit_logistic(rows, labels, prior, strength=1000)
    assert max(abs(c - p) for c, p in zip(coef, prior, strict=True)) < 0.1


def test_coefficients_to_weights_clip_floor_and_normalise():
    w = learning.coefficients_to_weights([2.0, -1.0, 0.0, 1.0])
    assert math.isclose(sum(w), 1.0) and w[1] >= learning.MIN_WEIGHT * 0.9 and w[0] > w[3]
    assert learning.coefficients_to_weights([-1.0, 0.0]) is None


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
    assert lw.weights["location"] > cfg.matching.weights.location * 2
    assert lw.weights["location"] == max(lw.weights.values())
    assert lw.accuracy > 0.65  # el a priori frena: con 80 valoraciones aún pesa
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
    assert cfg.matching.weights.skills == 0.35  # la config no se toca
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
    assert learning.apply_learned(AppConfig().matching).weights.location == pytest.approx(0.5)


def learning_json() -> str:
    import json

    w = {"skills": 0.1, "embedding": 0.1, "seniority": 0.1, "location": 0.5, "language": 0.1,
         "salary": 0.1}
    return json.dumps({"version": 1, "trained_at": "2026-12-01T00:00:00+00:00", "n": 20,
                       "likes": 10, "dislikes": 10, "accuracy": 0.9, "base": w, "weights": w,
                       "coefficients": w})
