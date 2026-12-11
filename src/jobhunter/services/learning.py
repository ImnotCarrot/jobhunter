"""Pesos del ranking ajustados con mis valoraciones (like/dislike).

Regla sencilla y explicable. Para cada factor de la puntuación (skills, seniority, ubicación,
idioma), cada uno entre 0 y 1:

1. `diferencia` = valor medio en las ofertas que me gustan − valor medio en las que no.
   Si es positiva, ese factor separa bien lo que me gusta: merece más peso.
2. `peso nuevo` = peso de app.yaml × (1 + STEP × diferencia × confianza), con un mínimo.
   `confianza` = n / (n + 10): con pocas valoraciones los pesos casi no se mueven.
3. Se normalizan para que sumen 1, igual que los de la configuración.

No toca `config/app.yaml`: el resultado vive en `data/learned_weights.json` y se borra para
restablecer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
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

FEATURES = ("skills", "seniority", "location", "language")
FILE_NAME = "learned_weights.json"
VERSION = 2  # la 1 (regresión logística) se ignora y se vuelve a entrenar
MIN_RATINGS = 10
MIN_PER_CLASS = 3
STEP = 2.0  # una diferencia de 0,5 con mucha confianza duplica el peso
PRIOR_RATINGS = 10  # valoraciones que hacen falta para que la confianza llegue a 0,5
MIN_WEIGHT = 0.02  # ningún factor desaparece del todo: la puntuación sigue siendo explicable

Example = dict[str, float | None]  # valor de cada factor (None si la oferta no lo tenía)


class LearningError(Exception):
    """No hay datos suficientes para ajustar los pesos; el mensaje dice qué hacer."""


@dataclass
class LearnedWeights:
    weights: dict[str, float]
    base: dict[str, float]
    gaps: dict[str, float]  # media en «me gusta» − media en «no me gusta», por factor
    n: int
    likes: int
    dislikes: int
    accuracy: float  # valoraciones que la nueva puntuación deja del lado correcto
    trained_at: str

    def to_json(self) -> dict[str, Any]:
        return {
            "version": VERSION, "trained_at": self.trained_at, "n": self.n,
            "likes": self.likes, "dislikes": self.dislikes, "accuracy": self.accuracy,
            "base": self.base, "weights": self.weights, "gaps": self.gaps,
        }  # fmt: skip


def weights_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_paths().data_dir) / FILE_NAME


# --------------------------------------------------------------------------- la regla (pura)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def feature_gaps(examples: list[Example], labels: list[int]) -> dict[str, float]:
    """Por factor: media en las que me gustan − media en las que no (0 si falta un lado)."""
    gaps = {}
    for k in FEATURES:
        liked = _mean([e[k] for e, y in zip(examples, labels, strict=True)
                       if y == 1 and e[k] is not None])  # fmt: skip
        disliked = _mean([e[k] for e, y in zip(examples, labels, strict=True)
                          if y == 0 and e[k] is not None])  # fmt: skip
        gaps[k] = 0.0 if liked is None or disliked is None else liked - disliked
    return gaps


def adjust_weights(base: dict[str, float], gaps: dict[str, float], n: int) -> dict[str, float]:
    """Sube el peso de los factores con diferencia positiva y baja el de los negativos."""
    confidence = n / (n + PRIOR_RATINGS)
    raw = {k: max(base[k] * (1 + STEP * gaps[k] * confidence), MIN_WEIGHT) for k in FEATURES}
    total = sum(raw.values())
    return {k: v / total for k, v in raw.items()}


def weighted_score(example: Example, weights: dict[str, float]) -> float:
    """Media ponderada de los factores que tiene la oferta (como hace el ranking)."""
    known = [k for k in FEATURES if example[k] is not None]
    total = sum(weights[k] for k in known)
    return sum(weights[k] * example[k] for k in known) / total if total else 0.0  # type: ignore[operator]


def accuracy(examples: list[Example], labels: list[int], weights: dict[str, float]) -> float:
    """Proporción de valoraciones del lado correcto del punto medio entre ambas medias."""
    scores = [weighted_score(e, weights) for e in examples]
    liked = _mean([s for s, y in zip(scores, labels, strict=True) if y == 1]) or 0.0
    disliked = _mean([s for s, y in zip(scores, labels, strict=True) if y == 0]) or 0.0
    middle = (liked + disliked) / 2
    hits = sum((s >= middle) == bool(y) for s, y in zip(scores, labels, strict=True))
    return hits / len(labels)


# --------------------------------------------------------------------------- datos


def collect_examples(sf: sessionmaker[Session]) -> tuple[list[Example], list[int]]:
    """Factores (0..1 o None) y etiqueta (1 like / 0 dislike) de las ofertas valoradas."""
    examples: list[Example] = []
    labels: list[int] = []
    with sf() as s:
        for job in s.scalars(select(Job).where(Job.user_feedback.is_not(None))):
            bd = job.score_breakdown or {}
            comps = bd.get("components") or {}
            if bd.get("excluded") or not comps:
                continue
            examples.append({k: (comps.get(k) or {}).get("value") for k in FEATURES})
            labels.append(1 if job.user_feedback == UserFeedback.LIKE else 0)
    return examples, labels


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
    """Ajusta los pesos con mis valoraciones y guarda `data/learned_weights.json`."""
    examples, labels = collect_examples(sf)
    likes = sum(labels)
    dislikes = len(labels) - likes
    if len(labels) < MIN_RATINGS or min(likes, dislikes) < MIN_PER_CLASS:
        raise LearningError(
            f"Hacen falta al menos {MIN_RATINGS} valoraciones con {MIN_PER_CLASS} «me gusta» y "
            f"{MIN_PER_CLASS} «no me gusta» sobre ofertas puntuadas (tienes {likes} y {dislikes}). "
            "Valora más ofertas en la Bandeja (L / K) o con `jobs rate <id> like|dislike`."
        )
    base = {k: v for k, v in app_cfg.matching.weights.model_dump().items() if k in FEATURES}
    gaps = feature_gaps(examples, labels)
    weights = adjust_weights(base, gaps, len(labels))
    lw = LearnedWeights(
        weights=weights, base=base, gaps=gaps, n=len(labels), likes=likes, dislikes=dislikes,
        accuracy=accuracy(examples, labels, weights), trained_at=(now or utcnow()).isoformat(),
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
        if d.get("version") != VERSION:
            return None  # formato antiguo: se vuelve a entrenar
        MatchingWeights(**d["weights"])  # suma 1 y no negativos
        return LearnedWeights(
            weights={k: float(d["weights"][k]) for k in FEATURES},
            base={k: float(d["base"][k]) for k in FEATURES},
            gaps={k: float(d["gaps"][k]) for k in FEATURES},
            n=int(d["n"]), likes=int(d["likes"]), dislikes=int(d["dislikes"]),
            accuracy=float(d["accuracy"]), trained_at=str(d["trained_at"]),
        )  # fmt: skip
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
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
