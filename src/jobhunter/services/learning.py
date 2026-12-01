"""Pesos del ranking aprendidos de mis valoraciones (like/dislike).

Modelo simple y explicable: regresión logística sobre los 6 componentes del desglose de la
puntuación (cada uno 0..1), entrenada con las ofertas que he valorado. Para no descontrolarse con
pocos datos, los coeficientes se **regularizan hacia los pesos de `app.yaml`** (a pocas
valoraciones casi no se mueven; con muchas mandan los datos). Los coeficientes negativos se
llevan a 0 y los pesos finales se normalizan a suma 1, igual que los de la config.

No toca `config/app.yaml`: el resultado vive en `data/learned_weights.json` y se borra para
restablecer. Solo estándar de Python (6 parámetros no justifican numpy/scikit-learn).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import AppConfig, MatchingConfig, MatchingWeights, get_paths
from jobhunter.db.base import utcnow
from jobhunter.db.models import Job, UserFeedback
from jobhunter.log import get_logger

log = get_logger("learning")

FEATURES = ("skills", "embedding", "seniority", "location", "language", "salary")
FILE_NAME = "learned_weights.json"
MIN_RATINGS = 10
MIN_PER_CLASS = 3
PRIOR_SCALE = 3.0  # coeficiente «a priori» = PRIOR_SCALE × peso de la config
PRIOR_STRENGTH = 10.0  # equivale a ~10 valoraciones de peso del a priori
MIN_WEIGHT = 0.02  # ningún factor desaparece del todo: la puntuación sigue siendo explicable


class LearningError(Exception):
    """No hay datos suficientes o no se puede entrenar; el mensaje dice qué hacer."""


@dataclass
class LearnedWeights:
    weights: dict[str, float]
    base: dict[str, float]
    coefficients: dict[str, float]
    n: int
    likes: int
    dislikes: int
    accuracy: float
    trained_at: str
    version: int = 1
    notes: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "version": self.version, "trained_at": self.trained_at, "n": self.n,
            "likes": self.likes, "dislikes": self.dislikes, "accuracy": self.accuracy,
            "base": self.base, "weights": self.weights, "coefficients": self.coefficients,
        }  # fmt: skip


def weights_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_paths().data_dir) / FILE_NAME


# --------------------------------------------------------------------------- modelo (puro)


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(min(z, 35.0), -35.0)))


def fit_logistic(
    rows: list[list[float]],
    labels: list[int],
    prior: list[float],
    *,
    strength: float = PRIOR_STRENGTH,
    iterations: int = 4000,
    lr: float = 0.5,
) -> tuple[list[float], float]:
    """Regresión logística (descenso de gradiente por lotes) con L2 hacia `prior`.

    Devuelve (coeficientes, intercepto). El intercepto no se penaliza.
    """
    n, k = len(rows), len(prior)
    coef, b = list(prior), 0.0
    denom = n + strength
    for _ in range(iterations):
        g = [0.0] * k
        gb = 0.0
        for x, y in zip(rows, labels, strict=True):
            err = _sigmoid(b + sum(c * v for c, v in zip(coef, x, strict=True))) - y
            gb += err
            for j in range(k):
                g[j] += err * x[j]
        for j in range(k):
            coef[j] -= lr * (g[j] + strength * (coef[j] - prior[j])) / denom
        b -= lr * gb / n
    return coef, b


def coefficients_to_weights(coef: list[float]) -> list[float] | None:
    """Negativos → 0, suelo `MIN_WEIGHT`, normalizado a suma 1. None si no queda señal positiva."""
    pos = [max(c, 0.0) for c in coef]
    total = sum(pos)
    if total <= 0:
        return None
    w = [max(p / total, MIN_WEIGHT) for p in pos]
    s = sum(w)
    return [v / s for v in w]


# --------------------------------------------------------------------------- datos


def collect_examples(sf: sessionmaker[Session]) -> tuple[list[dict[str, float | None]], list[int]]:
    """Componentes (0..1 o None) y etiqueta (1 like / 0 dislike) de las ofertas valoradas."""
    feats: list[dict[str, float | None]] = []
    labels: list[int] = []
    with sf() as s:
        for job in s.scalars(select(Job).where(Job.user_feedback.is_not(None))):
            bd = job.score_breakdown or {}
            comps = bd.get("components") or {}
            if bd.get("excluded") or not comps:
                continue
            feats.append({k: (comps.get(k) or {}).get("value") for k in FEATURES})
            labels.append(1 if job.user_feedback == UserFeedback.LIKE else 0)
    return feats, labels


def rating_counts(sf: sessionmaker[Session]) -> tuple[int, int]:
    """(me gusta, no me gusta) utilizables para entrenar."""
    _, labels = collect_examples(sf)
    likes = sum(labels)
    return likes, len(labels) - likes


def train_weights(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    *,
    data_dir: Path | None = None,
    now: datetime | None = None,
) -> LearnedWeights:
    """Entrena con mis valoraciones y guarda `data/learned_weights.json`."""
    feats, labels = collect_examples(sf)
    likes = sum(labels)
    dislikes = len(labels) - likes
    if len(labels) < MIN_RATINGS or min(likes, dislikes) < MIN_PER_CLASS:
        raise LearningError(
            f"Hacen falta al menos {MIN_RATINGS} valoraciones con {MIN_PER_CLASS} «me gusta» y "
            f"{MIN_PER_CLASS} «no me gusta» sobre ofertas puntuadas (tienes {likes} y {dislikes}). "
            "Valora más ofertas en la Bandeja (L / K) o con `jobs rate <id> like|dislike`."
        )
    means: dict[str, float] = {}
    for k in FEATURES:
        vals = [f[k] for f in feats if f[k] is not None]
        means[k] = sum(vals) / len(vals) if vals else 0.5
    rows = [[f[k] if f[k] is not None else means[k] for k in FEATURES] for f in feats]
    base = app_cfg.matching.weights.model_dump()
    prior = [PRIOR_SCALE * base[k] for k in FEATURES]
    coef, b = fit_logistic(rows, labels, prior)
    new = coefficients_to_weights(coef)
    if new is None:
        raise LearningError("Tus valoraciones no apuntan a ningún factor con claridad; se "
                            "mantienen los pesos de la configuración.")  # fmt: skip
    hits = sum(
        (_sigmoid(b + sum(c * v for c, v in zip(coef, x, strict=True))) >= 0.5) == bool(y)
        for x, y in zip(rows, labels, strict=True)
    )
    lw = LearnedWeights(
        weights=dict(zip(FEATURES, new, strict=True)),
        base={k: base[k] for k in FEATURES},
        coefficients=dict(zip(FEATURES, coef, strict=True)),
        n=len(labels), likes=likes, dislikes=dislikes, accuracy=hits / len(labels),
        trained_at=(now or utcnow()).isoformat(),
    )  # fmt: skip
    path = weights_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(lw.to_json(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    log.info("weights trained", n=lw.n, likes=likes, dislikes=dislikes)
    return lw


def load_learned_weights(data_dir: Path | None = None) -> LearnedWeights | None:
    """Pesos guardados, o None si no hay fichero o no es válido (se ignora, no se rompe)."""
    path = weights_path(data_dir)
    if not path.is_file():
        return None
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        MatchingWeights(**d["weights"])  # suma 1 y no negativos
        return LearnedWeights(
            weights={k: float(d["weights"][k]) for k in FEATURES},
            base={k: float(d["base"][k]) for k in FEATURES},
            coefficients={k: float(d["coefficients"][k]) for k in FEATURES},
            n=int(d["n"]), likes=int(d["likes"]), dislikes=int(d["dislikes"]),
            accuracy=float(d["accuracy"]), trained_at=str(d["trained_at"]),
            version=int(d.get("version", 1)),
        )  # fmt: skip
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        log.warning("learned weights file ignored")
        return None


def reset_weights(data_dir: Path | None = None) -> bool:
    """Borra los pesos aprendidos (vuelven los de la configuración). True si había."""
    path = weights_path(data_dir)
    if path.is_file():
        path.unlink()
        return True
    return False


def apply_learned(matching: MatchingConfig, data_dir: Path | None = None) -> MatchingConfig:
    """`matching` con los pesos aprendidos si existen y `use_learned_weights` está activo."""
    if not matching.use_learned_weights:
        return matching
    lw = load_learned_weights(data_dir)
    if lw is None:
        return matching
    return matching.model_copy(update={"weights": MatchingWeights(**lw.weights)})
