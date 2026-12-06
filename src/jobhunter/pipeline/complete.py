"""Completar una descripción recortada con el texto que copio yo desde mi navegador.

Adzuna solo entrega ~500 caracteres por API y su web rechaza clientes automáticos, así que la
oferta completa la abro y la copio yo (Ctrl+A, Ctrl+C). Aquí no hay E/S: se comprueba que el
texto copiado es de esa oferta (contiene el recorte que ya tenemos) y se quita lo que sobra de
la página (menús antes del recorte, «ofertas similares» y pie después).
"""

from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz

from jobhunter.pipeline.normalize import TRACKING_KEY_RE, clean_text

MIN_SNIPPET = 60  # con menos letras no se puede identificar la oferta por el recorte
MIN_SCORE = 85.0
MIN_GAIN = 50  # el texto completo tiene que aportar algo más que el recorte
MIN_WITHOUT_SNIPPET = 200
MAX_CHARS = 30_000

# Líneas cortas con las que empieza lo que ya no es la oferta.
_FOOTER_RE = re.compile(
    r"^(ofertas|empleos|trabajos|vacantes) (de empleo )?(similares|relacionad[oa]s)\b|"
    r"^(similar|related) jobs\b|^b[uú]squedas (similares|relacionadas)\b|"
    r"^(crear|activar) (una )?alerta\b|^recib(e|ir) (ofertas|empleos|alertas)\b|"
    r"^inscribirse en esta oferta$|^estad[ií]sticas para este empleo$|^tu\.nombre@email\.com$|"
    r"^pol[ií]tica de (privacidad|cookies)$|^aviso legal$|^©",
    re.I,
)


class CompletionError(ValueError):
    """El texto no sirve; `mismatch` indica que se puede forzar tras revisarlo."""

    def __init__(self, message: str, *, mismatch: bool = False) -> None:
        super().__init__(message)
        self.mismatch = mismatch


def _fold(text: str) -> tuple[str, list[int]]:
    """Solo letras y cifras, sin acentos ni mayúsculas, con la posición original de cada una."""
    chars: list[str] = []
    positions: list[int] = []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKD", ch.casefold()):
            if c.isalnum():
                chars.append(c)
                positions.append(i)
    return "".join(chars), positions


def _title_line(text: str, end: int, title: str) -> int:
    """Comienzo de la última línea con el puesto antes de `end`; sin ella, el principio."""
    wanted, _ = _fold(title)
    found = offset = 0
    for line in text[:end].split("\n"):
        if wanted and wanted in _fold(line)[0]:
            found = offset
        offset += len(line) + 1
    return found


def _locate(text: str, snippet: str, title: str) -> tuple[int, int] | None:
    """(comienzo de la oferta, comienzo del recorte) en `text`, o None si no parece la misma.

    Un recorte que empieza en puntos suspensivos (Jooble) sale de mitad de la oferta: esta
    empieza antes, en la línea del puesto.
    """
    folded, positions = _fold(text)
    needle, _ = _fold(snippet)
    if len(needle) >= MIN_SNIPPET:
        if len(folded) < len(needle):
            return None
        hit = fuzz.partial_ratio_alignment(needle, folded, score_cutoff=MIN_SCORE)
        if hit is None:
            return None
        start = max(0, hit.dest_start - hit.src_start)
    else:  # sin recorte (alertas de correo): al menos tiene que aparecer el puesto
        wanted, _ = _fold(title)
        start = folded.find(wanted) if wanted else -1
        if start < 0:
            return None
    pos = positions[start]
    line = text.rfind("\n", 0, pos) + 1
    match = line if not any(c.isalnum() for c in text[line:pos]) else pos
    if snippet.startswith(("…", "...")):
        return _title_line(text, match, title), match
    return match, match


def _cut_footer(text: str, keep: int) -> str:
    """Corta en el primer pie de página que aparezca después de los `keep` primeros caracteres."""
    offset = 0
    for line in text.split("\n"):
        if offset >= keep and len(line) < 80 and _FOOTER_RE.search(line.lstrip("• ")):
            return text[:offset].rstrip()
        offset += len(line) + 1
    return text


def extract_full_description(pasted: str, snippet: str, title: str, *, force: bool = False) -> str:
    """Descripción completa a partir del texto copiado. Lanza `CompletionError` si no sirve."""
    snippet = (snippet or "").strip()
    # La clave de seguimiento marca el final de la oferta: si va detrás del recorte, está entera
    # aunque apenas añada texto.
    if key := TRACKING_KEY_RE.search(pasted or ""):
        head = clean_text(pasted[: key.start()])
        found = _locate(head, snippet, title)
        if found is not None:
            result = head[found[0] :][:MAX_CHARS].strip()
            if len(result) >= (len(snippet) - MIN_GAIN if snippet else MIN_WITHOUT_SNIPPET):
                return result
    text = clean_text(pasted or "")
    found = _locate(text, snippet, title)
    if found is None:
        if not force:
            raise CompletionError(
                "El texto copiado no contiene el comienzo de esta oferta. Comprueba que has "
                "copiado la página correcta.",
                mismatch=True,
            )
        found = (0, 0)
    start, match = found
    result = _cut_footer(text[start:], match - start + max(len(snippet), MIN_WITHOUT_SNIPPET))
    result = result[:MAX_CHARS].strip()
    needed = len(snippet) + MIN_GAIN if snippet else MIN_WITHOUT_SNIPPET
    if len(result) < needed:
        raise CompletionError(
            "El texto copiado no es más largo que el que ya hay. Despliega la oferta entera "
            "antes de copiarla."
        )
    return result
