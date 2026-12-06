"""Tokens de diseño: colores base y tonos semánticos compartidos por QSS, widgets y delegates."""

from __future__ import annotations

BG = "#F8FAFC"
BORDER_STRONG = "#CBD5E1"
TEXT = "#0F172A"
TEXT_BODY = "#334155"
MUTED = "#64748B"
PRIMARY = "#4F46E5"

# tono -> (fondo, texto, borde)
TONES: dict[str, tuple[str, str, str]] = {
    "success": ("#ECFDF5", "#047857", "#A7F3D0"),
    "warning": ("#FFFBEB", "#B45309", "#FDE68A"),
    "info": ("#EFF6FF", "#1D4ED8", "#BFDBFE"),
    "indigo": ("#EEF2FF", "#4338CA", "#C7D2FE"),
    "danger": ("#FEF2F2", "#B91C1C", "#FECACA"),
    "neutral": ("#F1F5F9", "#64748B", "#E2E8F0"),
}

STATE_TONE = {
    "new": "neutral", "viewed": "info", "interesting": "indigo", "preparing": "warning", "ready": "success",
    "applied": "info", "interview": "indigo", "offer": "success", "rejected": "danger",
    "discarded": "neutral",
}  # fmt: skip
REMOTE_TONE = {"remote": "info", "hybrid": "indigo", "onsite": "neutral", "unknown": "neutral"}
SENIORITY_TONE = {"junior": "success", "mid": "warning", "senior": "danger", "unknown": "neutral"}


def score_tone(score: float | None) -> str:
    if score is None:
        return "neutral"
    if score >= 85:
        return "success"
    if score >= 65:
        return "indigo"
    if score >= 45:
        return "warning"
    return "neutral"
