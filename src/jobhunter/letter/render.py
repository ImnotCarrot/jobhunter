# ruff: noqa: E501  (plantillas OOXML literales)
"""Carta → HTML → PDF (Playwright, mismo estilo y fuente que el CV) y → DOCX.

El DOCX se escribe con `zipfile` + OOXML mínimo (stdlib): python-docx depende de lxml, cuya
DLL bloquea Smart App Control en este equipo (ver docs/DECISIONS.md, Fase 6).
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

import jinja2

from jobhunter.cv.labels import MONTHS
from jobhunter.cv.render import PdfRenderer, count_pages, font_css
from jobhunter.cv.tailored import TailoredCV
from jobhunter.letter.model import LetterBody

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

LABELS = {
    "es": {
        "team": "Equipo de selección",
        "subject": "Candidatura: {title}",
        "date": "{d} de {m} de {y}",
    },
    "en": {"team": "Hiring team", "subject": "Application: {title}", "date": "{d} {m} {y}"},
}

NAVY, MUTED, RULE = "1B2A3A", "5F6B76", "B5BCC3"


@dataclass
class LetterHeader:
    name: str
    headline: str = ""
    contact: list[str] = field(default_factory=list)
    date_line: str = ""
    recipient: list[str] = field(default_factory=list)
    subject: str = ""


def fmt_letter_date(d: date, lang: str) -> str:
    month = MONTHS[lang][d.month - 1]
    if lang == "es":
        month = month.lower()
    return LABELS[lang]["date"].format(d=d.day, m=month, y=d.year)


def build_header(
    tcv: TailoredCV, company: str, title: str, lang: str, today: date | None = None
) -> LetterHeader:
    b = tcv.basics
    contact = [x for x in (b.phone, b.email, b.location, *b.links.values()) if x]
    city = b.location.split(",")[0].strip()
    when = fmt_letter_date(today or date.today(), lang)
    L = LABELS[lang]
    return LetterHeader(
        name=b.name,
        headline=b.label.text if b.label else "",
        contact=contact,
        date_line=f"{city}, {when}" if city else when,
        recipient=[f"{L['team']} — {company}"] if company else [L["team"]],
        subject=L["subject"].format(title=title),
    )


@lru_cache(maxsize=1)
def _env() -> jinja2.Environment:
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=jinja2.select_autoescape(["html", "j2"]),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render_html(body: LetterBody, header: LetterHeader, lang: str) -> str:
    return (
        _env()
        .get_template("letter.html.j2")
        .render(
            body=body,
            h=header,
            lang=lang,
            font_css=font_css(),
            css=(TEMPLATES_DIR / "letter.css").read_text(encoding="utf-8"),
        )
    )


def render_pdf(
    renderer: PdfRenderer, body: LetterBody, header: LetterHeader, lang: str
) -> tuple[bytes, int]:
    pdf = renderer.pdf(render_html(body, header, lang))
    return pdf, count_pages(pdf)


# --------------------------------------------------------------------------- DOCX (OOXML)

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

# Calibri: Carlito (la fuente del PDF) es métrica-compatible con ella.
_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_W}">
<w:docDefaults>
<w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri" w:eastAsia="Calibri"/><w:sz w:val="22"/><w:szCs w:val="22"/><w:color w:val="111111"/><w:lang w:val="{{lang}}"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="300" w:lineRule="auto"/></w:pPr></w:pPrDefault>
</w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:rPr><w:b/><w:caps/><w:color w:val="{NAVY}"/><w:sz w:val="46"/><w:szCs w:val="46"/><w:spacing w:val="6"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="BodyText"><w:name w:val="Body Text"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="180"/></w:pPr></w:style>
</w:styles>"""


def _run(text: str, *, bold: bool = False, color: str = "", size: int = 0) -> str:
    rpr = ""
    if bold:
        rpr += "<w:b/>"
    if color:
        rpr += f'<w:color w:val="{color}"/>'
    if size:
        rpr += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    rpr = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _p(
    runs: str,
    *,
    style: str = "",
    after: int | None = None,
    before: int | None = None,
    border: bool = False,
) -> str:
    ppr = f'<w:pStyle w:val="{style}"/>' if style else ""
    if border:
        ppr += f'<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="6" w:color="{NAVY}"/></w:pBdr>'
    if after is not None or before is not None:
        ppr += (
            f'<w:spacing w:before="{before or 0}" w:after="{after if after is not None else 0}"/>'
        )
    ppr = f"<w:pPr>{ppr}</w:pPr>" if ppr else ""
    return f"<w:p>{ppr}{runs}</w:p>"


def build_docx(body: LetterBody, header: LetterHeader, lang: str) -> bytes:
    sep = _run("  |  ", color=RULE, size=20)
    contact = sep.join(_run(c, size=20) for c in header.contact)
    paras = [_p(_run(header.name), style="Title")]
    if header.headline:
        paras.append(_p(_run(header.headline, color=MUTED, size=21), before=40))
    paras.append(_p(contact, before=80, after=0, border=True))
    paras.append(_p(_run(header.date_line, color=MUTED), before=320))
    for i, line in enumerate(header.recipient):
        paras.append(_p(_run(line), before=200 if i == 0 else 0))
    paras.append(_p(_run(header.subject, bold=True, color=NAVY), before=240, after=280))
    paras.append(_p(_run(body.greeting), style="BodyText"))
    paras += [_p(_run(p), style="BodyText") for p in body.paragraphs]
    paras.append(_p(_run(body.sign_off), before=100))
    paras.append(_p(_run(header.name, bold=True), before=80))
    sect = (
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1247" '
        'w:bottom="1134" w:left="1134" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr>'
    )
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document '
        f'xmlns:w="{_W}"><w:body>{"".join(paras)}{sect}</w:body></w:document>'
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
        'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{escape(header.subject)}</dc:title><dc:creator>{escape(header.name)}"
        f"</dc:creator><dc:language>{lang}</dc:language></cp:coreProperties>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/document.xml", document)
        z.writestr(
            "word/styles.xml", _STYLES.replace("{lang}", "es-ES" if lang == "es" else "en-GB")
        )
        z.writestr("docProps/core.xml", core)
    return buf.getvalue()
