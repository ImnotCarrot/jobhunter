"""Descripción de una oferta como HTML propio: apartados, listas, tipografía única y resaltado.

Parte siempre del texto plano y lo escapa: ningún estilo ni enlace de la oferta llega a la
pantalla.
"""

from __future__ import annotations

from jobhunter.cv.aliases import TechAliases, get_aliases
from jobhunter.pipeline.highlight import TECH, find_highlights
from jobhunter.pipeline.match import detect_technologies
from jobhunter.pipeline.sections import SECTION_TITLES, STACK, Block, Section, parse_sections
from jobhunter.ui import theme
from jobhunter.ui.common import esc

FONT = "'Segoe UI Variable Text', 'Segoe UI', sans-serif"
LINE_HEIGHT = "160%"


def _high_contrast() -> bool:
    from jobhunter.ui.app import high_contrast  # import diferido: app importa las vistas

    return high_contrast()


class _Renderer:
    def __init__(self, aliases: TechAliases, plain_colors: bool) -> None:
        self.aliases = aliases
        # En alto contraste manda la paleta del sistema: solo se usa la negrita.
        self.brand = "" if plain_colors else f"color:{theme.PRIMARY};"
        self.soft = "" if plain_colors else f"background-color:{theme.TONES['indigo'][0]};"
        self.heading = "" if plain_colors else f"color:{theme.TEXT};"
        self.body = "" if plain_colors else f"color:{theme.TEXT_BODY};"

    def mark(self, text: str, section: str) -> str:
        out, last = [], 0
        for start, end, kind in find_highlights(text, self.aliases, section):
            style = f"font-weight:600;{self.brand}{'' if kind == TECH else self.soft}"
            out += [esc(text[last:start]), f'<span style="{style}">{esc(text[start:end])}</span>']
            last = end
        out.append(esc(text[last:]))
        return "".join(out)

    def block(self, b: Block, section: str) -> str:
        base = f"line-height:{LINE_HEIGHT};{self.body}"
        if b.kind == "ul":
            items = "".join(
                f'<li style="{base}margin-bottom:5px;">{self.mark(i, section)}</li>'
                for i in b.items
            )
            return f'<ul style="margin-top:0;margin-bottom:10px;">{items}</ul>'
        if b.kind == "h":
            return (f'<p style="{base}{self.heading}font-weight:600;margin-top:6px;'
                    f'margin-bottom:6px;">{self.mark(b.items[0], section)}</p>')  # fmt: skip
        return f'<p style="{base}margin-top:0;margin-bottom:10px;">{self.mark(b.items[0], section)}</p>'

    def title(self, text: str) -> str:
        return (f'<h3 style="font-size:12pt;font-weight:700;{self.heading}margin-top:14px;'
                f'margin-bottom:8px;">{esc(text)}</h3>')  # fmt: skip


def _with_stack(found: list[Section], text: str, aliases: TechAliases) -> list[Section]:
    """Si la oferta no trae apartado de stack, lo resume con las tecnologías que menciona."""
    if any(s.kind == STACK for s in found):
        return found
    techs = detect_technologies(aliases, text)
    if not techs:
        return found
    order = list(SECTION_TITLES)
    stack = Section(STACK, [Block("p", [" · ".join(techs)])])
    return sorted([*found, stack], key=lambda s: order.index(s.kind))


def _truncate(found: list[Section], limit: int) -> list[Section]:
    out, used = [], 0
    for section in found:
        kept = Section(section.kind)
        for block in section.blocks:
            items = []
            for item in block.items:
                if used >= limit:
                    break
                if used + len(item) > limit:
                    item = item[: limit - used].rsplit(" ", 1)[0] + "…"
                used += len(item)
                items.append(item)
            if items:
                kept.blocks.append(Block(block.kind, items))
        if kept.blocks:
            out.append(kept)
    return out


def description_html(
    text: str, *, limit: int | None = None, aliases: TechAliases | None = None,
    plain_colors: bool | None = None,
) -> str:  # fmt: skip
    """HTML de la ficha (o de un extracto de `limit` caracteres para la vista rápida)."""
    aliases = aliases or get_aliases()
    plain = _high_contrast() if plain_colors is None else plain_colors
    found = parse_sections(text)
    if not found:
        return "<p>(sin descripción)</p>"
    found = _with_stack(found, text, aliases)
    if limit is not None:
        found = _truncate(found, limit)
    r = _Renderer(aliases, plain)
    body = "".join(
        r.title(s.title) + "".join(r.block(b, s.kind) for b in s.blocks) for s in found
    )
    return f'<div style="font-family:{FONT};font-size:10.5pt;">{body}</div>'
