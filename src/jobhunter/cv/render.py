"""CV adaptado → HTML (Jinja2) → PDF (Playwright/Chromium), con control del nº de páginas.

Si no cabe en `max_pages`, se prueba con dos tamaños: el normal (10,3 pt) y el compacto
(`min_font_pt`, con menos espacio). Si aún no cabe, se va quitando lo menos relevante, de uno
en uno, siguiendo `TRIM_STEPS`. Lo recortado queda en `TailoredCV.omitted`.
Fuente: Carlito (SIL OFL, métrica de Calibri) embebida en base64; Chromium la incrusta (subset).
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import jinja2

from jobhunter.cv.labels import LABELS, fmt_date, fmt_periods, fmt_range
from jobhunter.cv.tailored import Omitted, TailoredCV

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
FONTS_DIR = TEMPLATES_DIR / "fonts"
BASE_FONT_PT = 10.3
FONT_FACES = (
    ("Carlito-Regular.ttf", 400, "normal"),
    ("Carlito-Bold.ttf", 700, "normal"),
    ("Carlito-Italic.ttf", 400, "italic"),
)


class RenderError(Exception):
    """No se pudo generar el PDF (Chromium no instalado, etc.); mensaje con la acción."""


@lru_cache(maxsize=1)
def font_css() -> str:
    rules = []
    for name, weight, style in FONT_FACES:
        data = base64.b64encode((FONTS_DIR / name).read_bytes()).decode("ascii")
        rules.append(
            "@font-face { font-family: 'Carlito'; "
            f"src: url(data:font/ttf;base64,{data}) format('truetype'); "
            f"font-weight: {weight}; font-style: {style}; }}"
        )
    return "\n".join(rules)


_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
_URL_RE = re.compile(r"^(https?://)?([\w-]+\.)+[a-z]{2,}(/\S*)?$", re.IGNORECASE)


def link_href(text: str) -> str:
    """Destino del enlace para un dato de contacto o una URL ("" si no es enlazable)."""
    text = text.strip()
    if _EMAIL_RE.match(text):
        return f"mailto:{text}"
    if _URL_RE.match(text):
        return text if text.lower().startswith(("http://", "https://")) else f"https://{text}"
    return ""


@lru_cache(maxsize=1)
def _env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=jinja2.select_autoescape(["html", "j2"]),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["href"] = link_href
    return env


def _dates(cv: TailoredCV) -> dict[str, str]:
    out = {}
    for x in cv.experience:
        if x.periods:
            out[x.id] = fmt_periods([(p.start, p.end) for p in x.periods], cv.lang)
        else:
            out[x.id] = fmt_range(x.start, x.end, cv.lang)
    for p in cv.projects:
        out[p.id] = fmt_range(p.start, p.end, cv.lang)
    for e in cv.education:
        out[e.id] = fmt_range(e.start, e.end, cv.lang)
    for c in cv.certifications:
        out[c.id] = fmt_date(c.date, cv.lang)
    return out


def _contact(cv: TailoredCV) -> list[str]:
    b = cv.basics
    items = [b.phone, b.email, b.location, *b.links.values(), *(e.text for e in b.extras)]
    return [i for i in items if i]


def render_html(cv: TailoredCV, font_pt: float = BASE_FONT_PT, spacing: float = 1.0) -> str:
    tpl = _env().get_template("cv.html.j2")
    return tpl.render(
        cv=cv,
        L=LABELS[cv.lang],
        dates=_dates(cv),
        contact=_contact(cv),
        css=(TEMPLATES_DIR / "cv.css").read_text(encoding="utf-8"),
        font_css=font_css(),
        font_pt=f"{font_pt:.2f}",
        spacing=f"{spacing:.2f}",
    )


def count_pages(pdf: bytes) -> int:
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return doc.page_count


class PdfRenderer:
    """Un Chromium para varias páginas (el ajuste de páginas renderiza varias veces)."""

    def __init__(self, page: Any) -> None:
        self._page = page

    def pdf(self, html: str) -> bytes:
        self._page.set_content(html, wait_until="load")
        self._page.evaluate("document.fonts.ready.then(() => true)")
        return self._page.pdf(format="A4", print_background=True, prefer_css_page_size=True)


@contextmanager
def open_renderer() -> Iterator[PdfRenderer]:
    try:
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
    except Exception as exc:  # noqa: BLE001
        raise RenderError(f"No se pudo iniciar Playwright ({type(exc).__name__}).") from None
    try:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception:  # noqa: BLE001
            raise RenderError(
                "No se pudo abrir Chromium. Ejecuta: uv run python -m playwright install chromium"
            ) from None
        try:
            yield PdfRenderer(browser.new_page())
        finally:
            browser.close()
    finally:
        pw.stop()


# --------------------------------------------------------------------------- ajuste de páginas


@dataclass
class RenderResult:
    pdf: bytes
    pages: int
    font_pt: float
    spacing: float
    cv: TailoredCV  # tal como se ha renderizado (con lo recortado fuera)
    omitted: list[Omitted] = field(default_factory=list)
    fits: bool = True


COMPACT_SPACING = 0.75  # espacios entre bloques en el tamaño compacto (1 = normal)


def _sizes(min_font_pt: float) -> list[tuple[float, float]]:
    """(letra, espaciado) que se prueban antes de recortar: normal y compacto."""
    return [(BASE_FONT_PT, 1.0), (min_font_pt, COMPACT_SPACING)]


# --------------------------------------------------------------------------- recorte
# Cada paso quita UN elemento (modifica el CV) y devuelve qué quitó, o None si no puede.


def _drop_weakest_bullet(entries: list[Any], reason: str) -> Omitted | None:
    """Bullet menos relevante de las entradas que tienen más de uno (se deja uno por entrada).
    A igual relevancia, el que va más abajo."""
    candidates = [(b.relevance, -i, e, b) for e in entries if len(e.bullets) > 1
                  for i, b in enumerate(e.bullets)]  # fmt: skip
    if not candidates:
        return None
    _, _, entry, bullet = min(candidates, key=lambda t: (t[0], t[1]))
    entry.bullets.remove(bullet)
    return Omitted(id=bullet.key, kind="bullet", reason=reason)


def _trim_non_technical_bullets(cv: TailoredCV) -> Omitted | None:
    return _drop_weakest_bullet([x for x in cv.experience if not x.technical],
                                "espacio (menos relevante)")  # fmt: skip


def _trim_technical_bullets(cv: TailoredCV) -> Omitted | None:
    entries = [*[x for x in cv.experience if x.technical], *cv.projects]
    return _drop_weakest_bullet(entries, "espacio (menos relevante)")


def _trim_project(cv: TailoredCV) -> Omitted | None:
    """El proyecto menos relevante (se deja uno)."""
    if len(cv.projects) < 2:
        return None
    p = min(reversed(cv.projects), key=lambda p: p.relevance)
    cv.projects.remove(p)
    return Omitted(id=p.id, kind="project", reason="espacio (menos relevante)")


def _trim_education_detail(cv: TailoredCV) -> Omitted | None:
    for e in reversed(cv.education):
        if e.details:
            return Omitted(id=e.details.pop().key, kind="detail", reason="espacio")
    return None


def _trim_skill(cv: TailoredCV) -> Omitted | None:
    """Una skill no destacada (no la pide la oferta) del grupo más largo."""
    groups = [g for g in cv.skills if any(not i.highlighted for i in g.items) and len(g.items) > 1]
    if not groups:
        return None
    g = max(groups, key=lambda g: len(g.items))
    item = next(i for i in reversed(g.items) if not i.highlighted)
    g.items.remove(item)
    return Omitted(id=f"{g.id}:{item.name}", kind="skill", reason="espacio (no pedida)")


def _trim_last_non_technical_bullet(cv: TailoredCV) -> Omitted | None:
    for x in reversed(cv.experience):
        if not x.technical and x.bullets:
            return Omitted(id=x.bullets.pop().key, kind="bullet",
                           reason="espacio (experiencia no técnica)")  # fmt: skip
    return None


TRIM_STEPS = (
    _trim_non_technical_bullets,  # 1. experiencia no técnica (se deja un bullet)
    _trim_technical_bullets,  # 2. experiencia técnica y proyectos (se deja uno por entrada)
    _trim_project,  # 3. proyectos sobrantes
    _trim_education_detail,  # 4. detalles de formación
    _trim_skill,  # 5. skills no pedidas
    _trim_last_non_technical_bullet,  # 6. lo último de la experiencia no técnica
)


def trim_once(cv: TailoredCV) -> Omitted | None:
    """Quita el elemento menos relevante: el primer paso de `TRIM_STEPS` que pueda."""
    for step in TRIM_STEPS:
        if (omitted := step(cv)) is not None:
            return omitted
    return None


def fit_and_render(
    renderer: PdfRenderer, cv: TailoredCV, *, max_pages: int, min_font_pt: float = 9.5
) -> RenderResult:
    """PDF que cabe en `max_pages`: tamaño normal, luego compacto y luego recortando."""
    work = cv.model_copy(deep=True)
    pdf, pages, font, spacing = b"", 0, BASE_FONT_PT, 1.0
    for font, spacing in _sizes(min_font_pt):
        pdf = renderer.pdf(render_html(work, font, spacing))
        pages = count_pages(pdf)
        if pages <= max_pages:
            return RenderResult(pdf, pages, font, spacing, work)
    omitted: list[Omitted] = []
    while pages > max_pages and (om := trim_once(work)) is not None:
        omitted.append(om)
        pdf = renderer.pdf(render_html(work, font, spacing))
        pages = count_pages(pdf)
    work.omitted = [*work.omitted, *omitted]
    return RenderResult(pdf, pages, font, spacing, work, omitted, pages <= max_pages)
