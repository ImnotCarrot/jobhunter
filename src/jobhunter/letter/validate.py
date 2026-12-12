"""Validador determinista de la carta (sin LLM). Ver docs/COVER_LETTER.md.

Usa el mismo motor que el CV (`CVValidator`: tecnologías con alias, facts, cifras, años, cargos
inflados) y añade lo propio de una carta, que sí puede citar la oferta:
- Sobre mí: `tech` (tecnología que no tengo; si la pide la oferta y la frase no la afirma como
  mía → aviso), `training` (solo de formación presentada como experiencia), `years_claim`,
  `role_inflation`, `offer_term` (requisito que no tengo presentado como propio), `number`,
  `unknown_term`.
- Sobre la empresa: solo vale lo que digan la oferta o mi nota. `proper_noun` (nombre propio que
  no está en la oferta, la nota ni el CV), `company_claim` (elogios/datos sin respaldo: «líder»,
  «fundada en», «cultura»… y frases sobre la empresa con palabras que no salen de ninguna fuente).
- Nombres exactos: `company_name` (literal; una variante parecida es error) y `job_title`.
- Forma: `length` (palabras del cuerpo y nº de párrafos), `placeholder`, `cliche`,
  `projects_mentioned` (aviso si no cita nada verificable de mi CV).
Cada violación lleva la frase completa donde está el problema (para marcarla en letter.md).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from rapidfuzz import fuzz

from jobhunter.cv import rules
from jobhunter.cv.aliases import TechAliases, norm_key
from jobhunter.cv.facts import extract_numbers
from jobhunter.cv.rules import Issue, Severity, digits
from jobhunter.cv.schema import PRESENT, MasterCV, date_key
from jobhunter.cv.tailored import TailoredCV
from jobhunter.cv.validate import (
    _BASE_WHITELIST,
    _CAP_WORD_RE,
    _ROLE_TERMS,
    _SENTENCE_BOUNDARY,
    _STOP,
    _TOKEN_RE,
    _TRAINING_WORDS,
    CVValidator,
    ValidationReport,
    Violation,
    _content_words,
    _in_folded,
    _looks_technical,
    _present,
    expand_glossary,
)
from jobhunter.letter.model import MARK_CLOSE, MARK_OPEN, LetterBody, count_words
from jobhunter.text import fold

# fmt: off
# Afirmaciones típicas sobre una empresa: solo valen si la oferta o la nota las respaldan.
_COMPANY_CLAIMS = (
    r"\blider", r"\bleader", r"\bleading\b", r"\breferente", r"\binnovador", r"\binnovac",
    r"\binnovat", r"\bprestigi", r"\bprestigious", r"\bcultura\b", r"\bculture\b", r"\bmision\b",
    r"\bmission\b", r"\bvalores\b", r"\bvalues\b", r"\bpremiad", r"\bpremio", r"\baward",
    r"\breconocid", r"\brenowned", r"\bconocid[ao]s? por", r"\bknown for\b", r"\bfundad[ao]",
    r"\bfounded\b", r"\bpioner", r"\bpioneer", r"\bvanguardia", r"\bcutting.edge",
    r"\bworld.class", r"\bbest.in.class", r"\breputa", r"\bfamos[ao]", r"\bfamous\b",
    r"\bcrecimiento\b", r"\bfast.growing\b", r"\bpresencia en\b", r"\bpresence in\b",
    r"\bclientes como\b", r"\bclients such as\b", r"\bcustomers such as\b", r"\bmillones de\b",
    r"\bmillions of\b",
)
# Elogios que también son cargos («lideré»): solo cuentan como dato de la empresa si la frase
# habla de la empresa.
_ROLEISH_CLAIMS = frozenset({r"\blider", r"\bleader", r"\bleading\b"})
# Frases que hablan de la empresa (además de su nombre).
_COMPANY_REF = re.compile(
    r"\b(?:vuestr\w*|vosotr\w*|os|su empresa|la empresa|sus clientes|su equipo|su producto"
    r"|sois|estais|teneis|ofreceis|buscais|trabajais|your|you|their|the company)\b"
)
# fmt: on
# Primera persona afirmando experiencia propia.
_CLAIM = re.compile(
    r"\b(?:he|hemos|tengo|tuve|mi experiencia|trabaje|desarrolle|use|utilice|programe|construi"
    r"|domino|conozco|manejo|i have|i've|ive|i had|my experience|i worked|i built|i used"
    r"|i developed|i know|experience (?:with|in))\b"
)
# La frase habla (también) de mí: lo nuevo suele ser sobre mí, y eso lo cubren las reglas de
# tecnologías, cifras y cargos.
# Sujeto en primera persona («me parece…» no cuenta: es la forma típica de un elogio).
_FIRST_PERSON = re.compile(
    r"\b(?:i|i'm|i've|my|mine|myself|me to|me for|yo|mi|mis|conmigo|tengo|busco|quiero|puedo"
    r"|creo|he|aprendi|trabaje|desarrolle|participe|hice|estudie|termine)\b"
)
# «Estoy terminando el ciclo», «expect to graduate in…»: formación en curso.
_STUDYING = re.compile(
    r"\b(?:finishing|completing|currently (?:studying|enrolled|pursuing)|expect(?:ed|ing)? to "
    r"graduate|will graduate|graduating (?:in|this|next)|about to graduate|terminando|finalizando"
    r"|cursando|acabando|me graduare|terminare|acabare|estoy estudiando|en curso|todavia estudio"
    r"|aun estudio)\b"
)
# Intención de aprender / reconocer que no se tiene: lo de la oferta se puede nombrar así.
_LEARNING = re.compile(
    r"aprend|formarme|aun no|todavia no|no he (?:trabajado|usado|utilizado)|sin experiencia"
    r"|me gustaria|me interesa|learn|not yet|haven'?t|have not|no experience|eager|would like"
    r"|keen|interested"
)
# fmt: off
# Vocabulario propio de una carta: no aporta hechos sobre la empresa.
_LETTER_GLUE = frozenset({
    "hola", "equipo", "seleccion", "puesto", "oferta", "candidatura", "empresa", "interes",
    "interesa", "aprender", "aportar", "crecer", "contribuir", "trabajar", "trabajo", "encaja",
    "encajar", "encajo", "motiva", "motivacion", "oportunidad", "conocer", "comentar", "detalles",
    "gustaria", "disponible", "disponibilidad", "entrevista", "saludo", "saludos", "gracias",
    "atencion", "tiempo", "adjunto", "curriculum", "perfil", "experiencia", "proyecto",
    "proyectos", "desarrollo", "software", "aplicar", "solicitud", "posicion", "vacante",
    "buscais", "busco", "buscando", "ofreceis", "describe", "describis", "mencionais", "menciona",
    "especialmente", "concretamente", "ademas", "tambien", "porque", "parte", "forma", "formar",
    "incorporarme", "incorporacion", "primer", "dia", "seguir", "creciendo", "manera", "llamado",
    "llama", "atrae", "atraen", "parece", "encaje", "venga", "bien", "hablar", "charlar", "gusto",
    "estare", "quedo", "espero", "pronto", "respuesta", "cuenta", "contais", "plantea",
    "planteais", "rol", "funciones", "tareas", "busqueda", "senalais", "pedis", "requisitos",
    "comentais", "indicais", "precisamente", "justo", "sobre", "todo", "hello", "team", "hiring",
    "role", "position", "opportunity", "application", "company", "learn", "learning", "contribute",
    "grow", "growing", "work", "working", "apply", "applying", "motivated", "describes", "mention",
    "mentions", "especially", "particularly", "happy", "glad", "available", "availability",
    "interview", "thank", "thanks", "time", "attached", "resume", "profile", "chance", "look",
    "looking", "forward", "hearing", "discuss", "details", "build", "building", "help", "part",
    "join", "joining", "bring", "excited", "interested", "interest", "kind", "regards", "best",
    "sincerely", "posting", "listing", "offer", "offers", "requirements", "mentioned", "stands",
    "appeals", "caught", "attention", "would", "like", "love", "keen", "first", "day", "talk",
    "chat", "convenient", "suits", "fits", "match", "matches", "exactly", "precisely",
    "specifically", "focus", "focuses", "emphasis", "your", "what",
    # narración de lo hecho (el qué y el con qué los comprueban las reglas de tecnologías)
    "monte", "montar", "stack", "resulta", "resulto", "familiar", "permitio", "ayudo", "sirvio",
    "obligo", "entender", "necesitaba", "necesita", "concreto", "concreta", "ejemplo", "real",
    "reales", "practico", "practica", "propio", "propia", "final", "parecido", "similar",
    "relevant", "example", "instance", "hands", "practical", "taught",
    "allowed", "helped", "gave", "mine", "own", "directly", "closely",
    "set", "ended", "end", "result", "results", "background", "includes", "include", "included",
    "worked", "experience", "experiences", "gained", "learned", "applied", "trayectoria",
    "incluye", "incluyo", "aprendido", "adquiri", "adquirido", "aplique",
    # palabras corrientes (verbos, adverbios) que no son hechos
    "todavia", "usado", "usar", "utilizar", "utilizado", "hecho", "hacer", "poder", "puedo",
    "quiero", "querer", "creo", "pienso", "saber", "ganas", "mucho", "mucha", "poco", "bastante",
    "mejor", "nuevo", "nueva", "cosas", "algo", "siempre", "ahora", "aunque", "mismo", "misma",
    "today", "still", "used", "want", "think", "believe", "really", "much", "many", "things",
    "something", "always", "already", "though", "although", "same", "able", "could", "should",
})
# fmt: on
_GLUE_PREFIXES = frozenset(w[:5] for w in _LETTER_GLUE if len(w) >= 5)
_LETTER_WHITELIST = frozenset({"cv", "api", "apis", "rrhh", "hr", "ok", "faq", "dam", "daw"})
_LEGAL_SUFFIX = re.compile(
    r"[,\s]+(?:s\.?\s?l\.?u?|s\.?\s?a\.?|inc\.?|ltd\.?|llc|gmbh|ag|b\.?v\.?|plc|corp\.?)\s*$", re.I
)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?;:])\s+", text) if s.strip()]


def _phrase_pattern(phrase: str) -> str | None:
    """Patrón plegado de un cliché, tolerante a género/número (-o/-a/-os/-as)."""
    words = re.findall(r"[a-z0-9]+", fold(phrase))
    if not words:
        return None
    parts = []
    for w in words:
        if len(w) > 3 and w[-1] in "oa":
            parts.append(re.escape(w[:-1]) + r"[oa]s?")
        else:
            parts.append(re.escape(w) + r"s?")
    return r"(?<![a-z0-9])" + r"[\s\-]+".join(parts) + r"(?![a-z0-9])"


def company_core(company: str) -> str:
    c = " ".join(company.split())
    return _LEGAL_SUFFIX.sub("", c).strip(" ,.") or c


def title_variants(title: str) -> list[str]:
    """Título exacto y su núcleo (sin paréntesis ni sufijos «- Madrid», «| Remote»…)."""
    t = " ".join(title.split())
    out = [t]
    core = " ".join(re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", t).split()).strip(" -–—|,")
    out.append(core)
    for sep in (" - ", " – ", " — ", " | ", ", ", " / "):
        if sep in core:
            head = core.split(sep)[0].strip()
            if len(head.split()) >= 2:
                out.append(head)
    return [v for v in dict.fromkeys(out) if v]


def quoted_phrases(markdown: str, heading: str = "nunca dir") -> list[str]:
    """Frases entre comillas de la sección de voice.md cuyo título contiene `heading`."""
    out: list[str] = []
    in_section = False
    for line in markdown.splitlines():
        if line.startswith("#"):
            in_section = heading in fold(line)
            continue
        if in_section:
            for m in re.finditer(r"[\"“«]([^\"”»]{3,120})[\"”»]", line):
                ph = m.group(1).strip().strip(".…¡!¿?").strip()
                if ph:
                    out.append(ph)
    return out


@dataclass
class _Entry:
    label: str
    names: list[str]
    techs: set[str]
    folded_names: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Sentence:
    """Una frase de la carta y lo que ya se sabe de ella."""

    text: str
    folded: str
    claims: bool  # afirma algo en primera persona («he trabajado con…»)
    learning: bool  # habla de aprender algo que aún no tiene
    as_training: bool  # lo presenta como formación («en el ciclo vi…»)
    named: list[_Entry]  # proyectos o experiencias del CV que nombra
    about_company: bool  # habla de la empresa


@dataclass(frozen=True)
class LetterRules:
    """Reglas de forma de la carta (de `letter` en app.yaml)."""

    min_words: int = 200
    max_words: int = 300
    length_tolerance: float = 0.0  # ±10 % = 0.1: fuera del rango pero dentro de esto, aviso
    banned_phrases: tuple[str, ...] = ()  # clichés
    company_claim_max_novel: int = 2  # palabras nuevas toleradas en una frase sobre la empresa


@dataclass
class LetterSources:
    """Todo lo que la carta puede citar."""

    company: str
    title: str
    job_text: str  # descripción + requisitos analizados
    note: str = ""
    tailored: TailoredCV | None = None
    extra_facts: list[str] = field(default_factory=list)  # perfil (disponibilidad…)
    voice: str = ""  # solo vocabulario de estilo, nunca hechos
    offer_terms: list[str] = field(default_factory=list)  # requisitos que no tengo


class LetterValidator:
    def __init__(
        self,
        cv: MasterCV,
        facts: Mapping[str, Any],
        aliases: TechAliases,
        src: LetterSources,
        rules: LetterRules | None = None,
    ) -> None:
        rules = rules or LetterRules()
        self.src = src
        self.aliases = aliases
        self.min_words, self.max_words = rules.min_words, rules.max_words
        self.max_novel = rules.company_claim_max_novel
        self.tolerance = rules.length_tolerance
        banned_phrases = rules.banned_phrases
        self.base = CVValidator(
            cv,
            facts,
            aliases,
            job_company=src.company,
            job_text=src.job_text,
            offer_terms=src.offer_terms,
        )
        tailored_text = ""
        if src.tailored is not None:
            tailored_text = "\n".join(t.text for _, _, t in src.tailored.iter_texts())
        me_extra = "\n".join([tailored_text, *src.extra_facts])
        self.me_folded = expand_glossary(self.base.corpus_folded + "\n" + fold(me_extra))
        self.offer_folded = fold(f"{src.title}\n{src.company}\n{src.job_text}")
        self.note_folded = fold(src.note)
        self.ext_folded = self.offer_folded + "\n" + self.note_folded
        self.all_folded = self.me_folded + "\n" + self.ext_folded
        self.all_words = set(re.findall(r"[a-z0-9]+", self.all_folded))
        self.ext_keys = {
            norm_key(t)
            for t in _TOKEN_RE.findall(f"{src.title}\n{src.company}\n{src.job_text}\n{src.note}")
        }
        self.offer_tech = self.base.detect_tech(f"{src.title}\n{src.job_text}\n{src.note}")
        nums = set(self.base.summary_numbers)
        for t in (tailored_text, src.job_text, src.note, src.title, *src.extra_facts):
            nums |= {digits(n) for n in extract_numbers(t)}
        self.allowed_numbers = {n for n in nums if n}
        ref = "\n".join([self.all_folded, fold(src.voice)])
        self.claim_ref_words = set(_content_words(ref))
        self.claim_ref_prefixes = {w[:5] for w in self.claim_ref_words if len(w) >= 5}
        self.company = src.company.strip()
        self.company_core = company_core(self.company)
        self.company_words = set(re.findall(r"[a-z0-9]+", fold(self.company)))
        self.titles = title_variants(src.title)
        self.banned = [
            (p, pat) for p in dict.fromkeys(banned_phrases) if (pat := _phrase_pattern(p))
        ]
        self.cv = cv
        # Lo que digo de mí se compara solo con mi CV (no con la oferta: copiar sus términos en
        # mis proyectos sería inventar).
        self.me_words = set(_content_words(self.me_folded))
        self.me_prefixes = {w[:5] for w in self.me_words if len(w) >= 5}
        self.entries = self._entries(cv)

    def _education_status(self, today: date | None = None) -> str:
        """studying (alguna en curso) | finished | ambiguous (termina este año, sin mes)."""
        today = today or date.today()
        now = (today.year, today.month, today.day)
        status = "finished"
        for e in self.cv.education:
            if not e.end or e.end == PRESENT:
                return "studying"
            key = date_key(e.end, end=True)
            if key is None or key >= now:
                if "-" not in e.end and key is not None and key[0] == today.year:
                    status = "ambiguous"
                else:
                    return "studying"
        return status

    def _entries(self, cv: MasterCV) -> list[_Entry]:
        """Proyectos y experiencias que una frase puede nombrar, con sus tecnologías."""
        out: list[_Entry] = []
        for x in cv.experience:
            names = [company_core(re.sub(r"\(.*?\)", "", x.company))]
            role = fold(x.role)
            if any(k in role for k in ("fct", "practica", "intern", "becari")):
                names += ["FCT", "my internship", "mis prácticas", "mi FCT"]
            texts = [b.text for b in x.bullets]
            techs = {self.aliases.normalize(t) for b in x.bullets for t in b.tech}
            out.append(_Entry(x.company, names, techs | self.base.detect_tech("\n".join(texts))))
        for p in cv.projects:
            texts = [p.name, p.description, *(b.text for b in p.bullets)]
            techs = {self.aliases.normalize(t) for t in [*p.tech, *(t for b in p.bullets
                                                                   for t in b.tech)]}  # fmt: skip
            out.append(_Entry(p.name, [p.name], techs | self.base.detect_tech("\n".join(texts))))
        for e in out:
            e.folded_names = [f for n in e.names if (f := " ".join(fold(n).split()))]
        return out

    # ------------------------------------------------------------------ API

    def check(self, body: LetterBody) -> ValidationReport:
        rep = ValidationReport()
        out = rep.violations
        blocks = [
            ("greeting", body.greeting),
            *((f"paragraphs[{i}]", p) for i, p in enumerate(body.paragraphs)),
            ("sign_off", body.sign_off),
        ]
        for path, text in blocks:
            for sent in _sentences(text):
                out.extend(self._check_sentence(sent, path))
        full = body.full_text
        out.extend(self._check_whole(body, full))
        rep.violations = _dedupe(out)
        return rep

    # ------------------------------------------------------------------ frase a frase

    def _check_sentence(self, sent: str, path: str) -> list[Violation]:
        """Aplica a una frase todas las reglas `_rule_*`."""
        s = self._prepare(sent)
        checks = (
            self._rule_placeholder, self._rule_cliche, self._rule_numbers, self._rule_years,
            self._rule_tech, self._rule_unknown_terms, self._rule_education_status,
            self._rule_offer_terms, self._rule_role_inflation, self._rule_proper_nouns,
            self._rule_company_claims, self._rule_novel_content,
        )  # fmt: skip
        return [
            Violation(rule, path, sent, reason, sev)
            for check in checks
            for rule, reason, sev in check(s)
        ]

    def _prepare(self, sent: str) -> _Sentence:
        folded = fold(sent)
        about_company = bool(_COMPANY_REF.search(folded)) or any(
            re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", folded)
            for w in self.company_words
            if len(w) > 2
        )
        return _Sentence(
            text=sent,
            folded=folded,
            claims=bool(_CLAIM.search(folded)),
            learning=bool(_LEARNING.search(folded)),
            as_training=bool(_TRAINING_WORDS.search(folded)),
            named=[e for e in self.entries if any(_in_folded(n, folded) for n in e.folded_names)],
            about_company=about_company,
        )

    # ------------------------------------------------------------------ reglas de una frase

    def _rule_placeholder(self, s: _Sentence) -> list[Issue]:
        return rules.placeholders(s.text)

    def _rule_cliche(self, s: _Sentence) -> list[Issue]:
        return [
            ("cliche", f"cliché prohibido «{phrase}»", "error")
            for phrase, pat in self.banned
            if re.search(pat, s.folded)
        ]

    def _rule_numbers(self, s: _Sentence) -> list[Issue]:
        return rules.numbers(s.text, s.folded, self.allowed_numbers, self.all_folded,
                             "tu CV, la oferta ni tu nota")  # fmt: skip

    def _rule_years(self, s: _Sentence) -> list[Issue]:
        return rules.years_claim(s.folded, self.base.tech_months)

    def _rule_tech(self, s: _Sentence) -> list[Issue]:
        """Tecnologías que no tengo, de formación como experiencia o en el proyecto equivocado."""
        out: list[Issue] = []
        for t in sorted(self.base.detect_tech(s.text)):
            if t in self.base.all_tech:
                if t in self.base.training and not s.as_training:
                    reason = (f"«{t}» es solo de formación: preséntala como tal (en el ciclo, en "
                              "clase), no como experiencia")  # fmt: skip
                    out.append(("training", reason, "error"))
                elif s.named and not any(t in e.techs for e in s.named):
                    where = ", ".join(e.label for e in s.named)
                    # Con lenguaje de formación puede ser legítimo («en clase vi SQL; en X usé
                    # Java»), pero también una atribución falsa: se avisa en vez de callar.
                    sev: Severity = "warning" if s.as_training else "error"
                    out.append(("entry_tech", f"«{t}» no figura en {where} en tu CV", sev))
            elif t in self.offer_tech and (s.learning or not s.claims):
                out.append(("tech", f"«{t}» lo pide la oferta pero no está en tu CV: no lo "
                            "presentes como tuyo", "warning"))  # fmt: skip
            else:
                out.append(("tech", f"la tecnología «{t}» no está en tu CV maestro", "error"))
        return out

    def _rule_unknown_terms(self, s: _Sentence) -> list[Issue]:
        out: list[Issue] = []
        for tok in _TOKEN_RE.findall(s.text):
            tok = tok.rstrip(".-/")
            if not _looks_technical(tok) or self.aliases.is_known(tok):
                continue
            k = norm_key(tok)
            if k in self.base.corpus_keys or k in self.ext_keys:
                continue
            if fold(tok) in _BASE_WHITELIST or fold(tok) in _LETTER_WHITELIST:
                continue
            out.append(("unknown_term", f"«{tok}» no aparece en tu CV, la oferta ni tu nota",
                        "error"))  # fmt: skip
        return out

    def _rule_education_status(self, s: _Sentence) -> list[Issue]:
        """«Estoy terminando el ciclo» cuando según el CV ya terminó."""
        if not _STUDYING.search(s.folded):
            return []
        status = self._education_status()
        if status == "finished":
            return [("education_status", "dice que aún estudias, pero según tu CV tu formación "
                     "ya terminó", "error")]  # fmt: skip
        if status == "ambiguous":
            return [("education_status", "dice que aún estudias; tu CV no deja claro si ya "
                     "terminaste (pon el mes de fin en master_cv.yaml)", "warning")]  # fmt: skip
        return []

    def _rule_offer_terms(self, s: _Sentence) -> list[Issue]:
        """Requisitos de la oferta que no tengo, presentados como propios."""
        tech_keys = {norm_key(t) for t in self.base.detect_tech(s.text)}
        sev: Severity = "error" if s.claims and not s.learning else "warning"
        out: list[Issue] = []
        for term in self.base.offer_terms:
            if norm_key(self.aliases.normalize(term)) in tech_keys:
                continue  # ya lo cubre la regla de tecnologías
            if _in_folded(term, s.folded) and not _in_folded(term, self.me_folded):
                out.append(("offer_term", f"«{term}» lo pide la oferta pero no está en tu CV "
                            "maestro", sev))  # fmt: skip
        return out

    def _rule_role_inflation(self, s: _Sentence) -> list[Issue]:
        """Cargos o niveles («senior», «lideré») que no están en mi CV."""
        praise = s.about_company and any(re.search(p, s.folded) for p in _COMPANY_CLAIMS)
        out: list[Issue] = []
        for pat in _ROLE_TERMS:
            m = re.search(pat + r"[a-z]*", s.folded)
            if not m or re.search(pat, self.me_folded):
                continue
            sev: Severity = "error"
            if re.search(pat, self.ext_folded) or praise:
                # Habla de la oferta («el mentor que ofrecéis») o elogia a la empresa (lo cubre
                # `company_claim`): solo cuenta si lo afirma como propio.
                if not s.claims:
                    continue
                sev = "warning"
            out.append(("role_inflation", f"«{m.group(0)}» no está en tu CV (cargo o nivel no "
                        "respaldado)", sev))  # fmt: skip
        return out

    def _rule_proper_nouns(self, s: _Sentence) -> list[Issue]:
        out: list[Issue] = []
        for m in _CAP_WORD_RE.finditer(s.text):
            w = fold(m.group(0))
            prev = s.text[: m.start()].rstrip()
            if not prev or prev[-1] in _SENTENCE_BOUNDARY:
                continue  # a principio de frase va en mayúscula cualquier palabra
            if w in self.all_words or w in _BASE_WHITELIST or w in self.company_words:
                continue
            if self.aliases.is_known(m.group(0)):
                continue
            out.append(("proper_noun", f"«{m.group(0)}» no está en la oferta, tu nota ni tu CV",
                        "error"))  # fmt: skip
        return out

    def _rule_company_claims(self, s: _Sentence) -> list[Issue]:
        """Elogios o datos de la empresa («líder», «fundada en») que no respaldan oferta ni nota."""
        out: list[Issue] = []
        for pat in _COMPANY_CLAIMS:
            if pat in _ROLEISH_CLAIMS and not s.about_company:
                continue
            m = re.search(pat + r"[a-z]*", s.folded)
            if not m or re.search(pat, self.ext_folded):
                continue
            # Por raíz: «values» vale si la oferta dice «What we value».
            stem = re.escape(re.sub(r"[^a-z]", "", m.group(0))[:5])
            if not re.search(rf"(?<![a-z]){stem}", self.ext_folded):
                out.append(("company_claim", f"«{m.group(0)}»: dato o elogio sobre la empresa "
                            "que no dice la oferta ni tu nota", "error"))  # fmt: skip
        return out

    def _rule_novel_content(self, s: _Sentence) -> list[Issue]:
        """Palabras de contenido que no salen de ninguna fuente: hechos nuevos."""
        if s.about_company:
            novel = self._novel(s.folded)
            if len(novel) <= self.max_novel:
                return []
            sev: Severity = "warning" if _FIRST_PERSON.search(s.folded) else "error"
            return [("company_claim", "frase sobre la empresa con contenido que no sale de la "
                     "oferta, tu nota ni tu CV: " + ", ".join(novel[:6]), sev)]  # fmt: skip
        if s.named or _FIRST_PERSON.search(s.folded):
            # Lo que cuento de mis proyectos/prácticas: contenido nuevo = hecho nuevo.
            novel = self._novel(s.folded, self.me_words, self.me_prefixes)
            if len(novel) <= self.max_novel:
                return []
            sev = "error" if s.named else "warning"
            what = ", ".join(e.label for e in s.named) if s.named else "ti"
            return [("novel_claim", f"cuenta sobre {what} cosas que no están en tu CV: "
                     + ", ".join(novel[:6]), sev)]  # fmt: skip
        return []

    def _novel(
        self, folded: str, ref_words: set[str] | None = None, ref_prefixes: set[str] | None = None
    ) -> list[str]:
        if ref_words is None:
            ref_words, ref_prefixes = self.claim_ref_words, self.claim_ref_prefixes
        out: list[str] = []
        for w in _content_words(folded):
            if w in _STOP or w in out or w in self.company_words:
                continue
            if w in _LETTER_GLUE or (len(w) >= 5 and w[:5] in _GLUE_PREFIXES):
                continue
            if _present(w, ref_words, ref_prefixes or set()):
                continue
            out.append(w)
        return out

    # ------------------------------------------------------------------ carta completa

    def _check_whole(self, body: LetterBody, full: str) -> list[Violation]:
        out: list[Violation] = []

        def add(rule: str, reason: str, text: str = "", sev: Severity = "error") -> None:
            out.append(Violation(rule, "letter", text, reason, sev))

        n = body.word_count()
        if n < self.min_words or n > self.max_words:
            lo = self.min_words * (1 - self.tolerance)
            hi = self.max_words * (1 + self.tolerance)
            sev: Severity = "warning" if lo <= n <= hi else "error"
            gap = (
                f"faltan al menos {self.min_words - n}"
                if n < self.min_words
                else f"sobran {n - self.max_words}"
            )
            add("length", f"{n} palabras en el cuerpo ({gap}; rango {self.min_words}–"
                          f"{self.max_words})", sev=sev)  # fmt: skip
        if not 3 <= len(body.paragraphs) <= 4:
            add("length", f"{len(body.paragraphs)} párrafo(s) (se esperan 3–4)", sev="warning")
        # nombre exacto de la empresa
        if self.company:
            if self.company not in full and self.company_core not in full:
                add("company_name", f"no aparece el nombre exacto de la empresa «{self.company}»")
            for cand, sent in self._company_variants(body):
                add(
                    "company_name",
                    f"«{cand}» no es el nombre exacto de la empresa «{self.company_core}»",
                    sent,
                )
        # título exacto del puesto
        if self.titles:
            low = " ".join(full.split()).lower()
            if not any(t.lower() in low for t in self.titles):
                add("job_title", f"no aparece el título exacto del puesto «{self.titles[-1]}»")
        # algo verificable de mi CV
        names = [p.name for p in self.cv.projects]
        names += [re.sub(r"\(.*?\)", "", x.company).strip() for x in self.cv.experience]
        names += [e.institution for e in self.cv.education]
        names += [e.degree for e in self.cv.education]
        names += ["FCT", "DAM", "DAW"]
        ff = fold(full)
        cited = [x for x in names if x and _in_folded(" ".join(fold(x).split()), ff)]
        if not cited:
            add(
                "projects_mentioned",
                "no cita ningún proyecto, prácticas o formación concretos de tu CV",
                sev="warning",
            )
        return out

    def _company_variants(self, body: LetterBody) -> list[tuple[str, str]]:
        """Variantes parecidas al nombre de la empresa pero no idénticas («Docplaner»)."""
        core = self.company_core
        n = len(core.split())
        if not core or n > 4:
            return []
        out: list[tuple[str, str]] = []
        for block in [body.greeting, *body.paragraphs, body.sign_off]:
            for sent in _sentences(block):
                toks = [(m.group(0), m.start()) for m in re.finditer(r"[\w&+.\-]+", sent)]
                for i in range(len(toks) - n + 1):
                    start = toks[i][1]
                    cand = " ".join(t for t, _ in toks[i : i + n])
                    cand = re.sub(r"(?:['’]s|\.)$", "", cand)
                    if cand == core or cand == self.company:
                        continue
                    prev = sent[:start].rstrip()
                    if not prev or prev[-1] in _SENTENCE_BOUNDARY:
                        continue  # a principio de frase puede ser una palabra corriente
                    similar = cand.lower() == core.lower() or (
                        fuzz.ratio(cand.lower(), core.lower()) >= 80
                        and cand.lower() not in self.all_words
                        and not self.aliases.is_known(cand)
                    )
                    if similar and (cand, sent) not in out:
                        out.append((cand, sent))
        return out


def mark_problems(body: LetterBody, report: ValidationReport) -> LetterBody:
    """Envuelve en ⟦…⟧ las frases con errores (para editarlas en letter.md)."""
    bad = {v.text for v in report.errors if v.text and v.path != "letter"}
    bad |= {v.text for v in report.errors if v.path == "letter" and v.text}

    def mark(text: str) -> str:
        for s in sorted(bad, key=len, reverse=True):
            if s in text and f"{MARK_OPEN}{s}" not in text:
                text = text.replace(s, f"{MARK_OPEN}{s}{MARK_CLOSE}")
        return text

    return LetterBody(
        greeting=mark(body.greeting),
        paragraphs=[mark(p) for p in body.paragraphs],
        sign_off=mark(body.sign_off),
    )


def _dedupe(vs: list[Violation]) -> list[Violation]:
    seen: set[tuple[str, str, str]] = set()
    out = []
    for v in vs:
        k = (v.rule, v.text, v.reason)
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def feedback_text(report: ValidationReport) -> str:
    """Errores para reenviar al LLM, con la frase afectada."""
    lines = []
    for v in report.errors:
        where = f" — en: «{v.text}»" if v.text else ""
        lines.append(f"- [{v.rule}] {v.reason}{where}")
    return "\n".join(lines)


__all__ = [
    "LetterRules",
    "LetterSources",
    "LetterValidator",
    "count_words",
    "feedback_text",
    "mark_problems",
    "quoted_phrases",
    "title_variants",
]
