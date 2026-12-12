"""Small text helpers shared by the pipeline, the validators and the services."""

from __future__ import annotations

import unicodedata


def fold(s: str) -> str:
    """Minúsculas y sin tildes: «Gestión» → «gestion»."""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
