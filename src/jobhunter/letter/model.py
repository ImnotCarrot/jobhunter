"""Cuerpo de la carta (salida estructurada del LLM y formato de letter.md)."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

MARK_OPEN, MARK_CLOSE = "⟦", "⟧"
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


class LetterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    greeting: str = Field(description="Saludo, p. ej. «Hola, equipo de selección de X:»")
    paragraphs: list[str] = Field(description="3 o 4 párrafos del cuerpo, sin saludo ni firma")
    sign_off: str = Field(description="Despedida breve sin el nombre, p. ej. «Un saludo,»")

    def clean(self) -> LetterBody:
        """Espacios normalizados y párrafos vacíos fuera."""
        return LetterBody(
            greeting=" ".join(self.greeting.split()),
            paragraphs=[p for p in (" ".join(x.split()) for x in self.paragraphs) if p],
            sign_off=" ".join(self.sign_off.split()),
        )

    @property
    def body_text(self) -> str:
        return "\n\n".join(self.paragraphs)

    @property
    def full_text(self) -> str:
        return "\n\n".join([self.greeting, *self.paragraphs, self.sign_off])

    def word_count(self) -> int:
        return count_words(self.body_text)


def count_words(text: str) -> int:
    return len(re.findall(r"[\w’'][\w’'\-./+#]*", text))


def to_markdown(body: LetterBody, header_comment: str = "", footer_comment: str = "") -> str:
    parts = []
    if header_comment:
        parts.append(f"<!-- {header_comment} -->")
    parts += [body.greeting, *body.paragraphs, body.sign_off]
    text = "\n\n".join(parts) + "\n"
    if footer_comment:
        text += f"\n<!--\n{footer_comment}\n-->\n"
    return text


def from_markdown(text: str) -> LetterBody:
    """letter.md (editado a mano) → cuerpo. Primer bloque = saludo, último = despedida."""
    text = _COMMENT_RE.sub("", text.replace("\r\n", "\n"))
    text = text.replace(MARK_OPEN, "").replace(MARK_CLOSE, "")
    blocks = [" ".join(b.split()) for b in re.split(r"\n\s*\n", text)]
    blocks = [b for b in blocks if b]
    if len(blocks) < 3:
        raise ValueError(
            "letter.md debe tener saludo, al menos un párrafo y despedida, "
            "separados por líneas en blanco"
        )
    return LetterBody(greeting=blocks[0], paragraphs=blocks[1:-1], sign_off=blocks[-1])
