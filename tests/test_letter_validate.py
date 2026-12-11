"""Validador de la carta (determinista): datos inventados sobre mí y sobre la empresa, nombres
exactos, clichés, longitud y placeholders. CV ficticio de ejemplo (Lucía, Valencia)."""

import pytest

from jobhunter.config import DEFAULT_BANNED_PHRASES
from jobhunter.cv.tailored import base_from_master
from jobhunter.letter.model import LetterBody, from_markdown, to_markdown
from jobhunter.letter.validate import (
    LetterRules,
    LetterSources,
    LetterValidator,
    mark_problems,
    quoted_phrases,
    title_variants,
)

OFFER = (
    "En Acme Logística buscamos un Desarrollador Junior Python para el equipo de backend. "
    "Trabajarás con Python, Django y PostgreSQL desarrollando APIs para la plataforma de "
    "seguimiento de envíos que usan nuestros clientes. Hacemos revisiones de código en "
    "parejas, tests automáticos y despliegues frecuentes. Valoramos Kubernetes y AWS. "
    "Ofrecemos formación, un mentor y trabajo en remoto desde España."
)
GREETING = "Hola, equipo de selección de Acme Logística:"
P1 = (
    "Os escribo por el puesto de Desarrollador Junior Python. Me interesa especialmente que "
    "el equipo de backend desarrolle APIs para la plataforma de seguimiento de envíos y que "
    "trabajéis con revisiones de código en parejas y tests automáticos, porque es justo la "
    "forma de trabajar en la que quiero seguir creciendo."
)
P2 = (
    "En mis prácticas de FCT en Hortaliza Digital desarrollé 6 endpoints REST con Django REST "
    "Framework para el módulo de pedidos de una tienda online, y escribí tests con pytest que "
    "elevaron la cobertura de ese módulo del 40 % al 70 %. En mi proyecto final, PadelBook, "
    "monté el backend en Django con PostgreSQL y autenticación por sesión y lo desplegué con "
    "Docker Compose, así que el stack de la oferta me resulta familiar."
)
P3 = (
    "Además del backend, maqueté pantallas del panel de administración en React a partir de "
    "diseños de Figma, lo que me obligó a entender bien qué necesitaba cada pantalla de la API. "
    "Me gusta escribir código testeado y entender el negocio que hay detrás, y aprendo rápido "
    "cuando tengo revisiones de código que me dicen qué mejorar."
)
P4 = (
    "Kubernetes y AWS todavía no los he usado, y me gustaría aprenderlos con el mentor y la "
    "formación que ofrecéis. Si encaja con lo que buscáis, comentamos detalles cuando os venga "
    "bien."
)
SIGN = "Un saludo,"


@pytest.fixture
def make(example_cv, aliases):
    cv, facts = example_cv
    tcv = base_from_master(cv, 1, "es", "light")

    def build(note: str = "", **kw) -> LetterValidator:
        src = LetterSources(
            company=kw.pop("company", "Acme Logística"),
            title=kw.pop("title", "Desarrollador Junior Python"),
            job_text=OFFER,
            note=note,
            tailored=tcv,
            offer_terms=["Kubernetes", "AWS"],
            voice=kw.pop("voice", ""),
        )
        kw.setdefault("banned_phrases", DEFAULT_BANNED_PHRASES)
        kw["banned_phrases"] = tuple(kw["banned_phrases"])
        return LetterValidator(cv, facts, aliases, src, LetterRules(**kw))

    return build


def letter(*paragraphs: str, greeting: str = GREETING, sign: str = SIGN) -> LetterBody:
    return LetterBody(greeting=greeting, paragraphs=list(paragraphs or (P1, P2, P3, P4)),
                      sign_off=sign)  # fmt: skip


def rules(rep, severity: str = "error") -> set[str]:
    vs = rep.errors if severity == "error" else rep.warnings
    return {v.rule for v in vs}


def test_valid_letter_passes(make) -> None:
    body = letter()
    assert 200 <= body.word_count() <= 300, body.word_count()
    rep = make().check(body)
    assert rep.ok, rep.as_dict()["errors"]


# --------------------------------------------------------------------------- empresa


@pytest.mark.parametrize(
    "sentence",
    [
        "Acme Logística es líder en el sector de la logística en España.",
        "Sé que Acme Logística fue fundada en 2010 y no ha parado de crecer.",
        "Admiro vuestra presencia en 30 países y vuestra cultura de innovación.",
        "Me atrae trabajar en un producto como TrackFlow, que usan miles de tiendas.",
        "Vuestra apuesta por la sostenibilidad y el comercio justo me parece admirable.",
    ],
)
def test_invented_company_facts_are_rejected(make, sentence) -> None:
    rep = make().check(letter(P1 + " " + sentence, P2, P3, P4))
    bad = {v.rule for v in rep.errors if v.text == sentence}
    assert bad & {"company_claim", "number", "proper_noun", "unknown_term"}, rep.as_dict()


def test_company_facts_from_note_are_allowed(make) -> None:
    note = "Me lo recomendó Marta, que trabaja allí; la empresa apuesta por la sostenibilidad."
    sentence = "Marta me habló de vuestra apuesta por la sostenibilidad."
    body = letter(P1, P2, P3 + " " + sentence, P4)
    assert not make(note=note).check(body).errors
    assert make().check(body).errors  # sin la nota, es inventado


def test_wrong_company_name(make) -> None:
    body = letter(P1.replace("Os escribo", "Os escribo a Acme Logistica"), P2, P3, P4,
                  greeting="Hola, equipo de selección:")  # fmt: skip
    rep = make().check(body)
    assert "company_name" in rules(rep)
    reasons = " ".join(v.reason for v in rep.errors)
    assert "Logistica" in reasons


def test_company_name_missing(make) -> None:
    rep = make().check(letter(greeting="Hola, equipo de selección:"))
    assert "company_name" in rules(rep)


def test_company_legal_suffix_is_optional(make) -> None:
    rep = make(company="Acme Logística S.L.").check(letter())
    assert "company_name" not in rules(rep)


def test_job_title_must_be_exact(make) -> None:
    body = letter(P1.replace("Desarrollador Junior Python", "Programador Python Junior"), P2,
                  P3, P4)  # fmt: skip
    assert "job_title" in rules(make().check(body))


def test_job_title_core_without_suffix(make) -> None:
    v = make(title="Desarrollador Junior Python (m/f/d) - Remoto")
    assert "job_title" not in rules(v.check(letter()))
    assert title_variants("Desarrollador Junior Python (m/f/d) - Remoto")[-1] == (
        "Desarrollador Junior Python"
    )


# --------------------------------------------------------------------------- sobre mí


@pytest.mark.parametrize(
    ("sentence", "rule"),
    [
        ("He desplegado servicios en Kubernetes en producción.", "tech"),
        ("También tengo experiencia con GraphQL y Redis.", "tech"),
        ("Tengo 3 años de experiencia como desarrolladora.", "years_claim"),
        ("Lideré un equipo de cinco personas en las prácticas.", "role_inflation"),
        ("Conseguí reducir el tiempo de respuesta un 35 %.", "number"),
    ],
)
def test_invented_facts_about_me(make, sentence, rule) -> None:
    rep = make().check(letter(P1, P2 + " " + sentence, P3, P4))
    assert rule in {v.rule for v in rep.errors if v.text == sentence}, rep.as_dict()


def test_offer_tech_as_learning_goal_is_only_a_warning(make) -> None:
    rep = make().check(letter())
    assert rep.ok
    assert "tech" in rules(rep, "warning")  # Kubernetes/AWS: «todavía no los he usado»


# --------------------------------------------------------------------------- forma


@pytest.mark.parametrize(
    "sentence",
    [
        "Soy una persona apasionada por la tecnología.",
        "Me considero proactiva y dinámica.",
        "Creo que soy la persona idónea para el puesto.",
        "Me encantaría unirme a un equipo joven y dinámico.",
    ],
)
def test_cliches(make, sentence) -> None:
    rep = make().check(letter(P1, P2, P3 + " " + sentence, P4))
    assert "cliche" in {v.rule for v in rep.errors if v.text == sentence}


def test_cliches_from_voice_md(make) -> None:
    voice = '## Cosas que nunca diría\n- Fórmulas: "Quedo a su entera disposición", "sinergias".\n'
    assert quoted_phrases(voice) == ["Quedo a su entera disposición", "sinergias"]
    banned = [*DEFAULT_BANNED_PHRASES, "aportar valor añadido"]
    v = make(banned_phrases=banned)
    body = letter(P1, P2, P3 + " Quiero aportar valor añadido.", P4)
    assert "cliche" in rules(v.check(body))


@pytest.mark.parametrize("n_paragraphs", [1, 2])
def test_too_short(make, n_paragraphs) -> None:
    rep = make().check(letter(*[P1, P2][:n_paragraphs]))
    assert "length" in rules(rep)


def test_too_long(make) -> None:
    rep = make().check(letter(P1, P2 + " " + P2, P3 + " " + P3, P4))
    assert "length" in rules(rep)


def test_length_is_configurable(make) -> None:
    assert "length" in rules(make(min_words=50, max_words=150).check(letter()))  # 212
    assert "length" not in rules(make(min_words=50, max_words=160).check(letter(P1, P2, P4)))


@pytest.mark.parametrize("ph", ["[Nombre del recruiter]", "{{empresa}}", "TODO", "XXX"])
def test_placeholders(make, ph) -> None:
    rep = make().check(letter(P1, P2, P3, P4 + f" Gracias, {ph}."))
    assert "placeholder" in rules(rep)


def test_no_verifiable_project_is_a_warning(make) -> None:
    generic = (
        "Tengo formación en desarrollo y quiero seguir aprendiendo en un equipo con revisiones "
        "de código y tests automáticos, porque así es como mejor aprendo y donde creo que puedo "
        "aportar trabajo cuidado desde el primer día."
    )
    rep = make().check(letter(P1, generic, P3.split(".")[1] + ".", P4))
    assert "projects_mentioned" in rules(rep, "warning")


# --------------------------------------------------------------------------- letter.md


def test_markdown_roundtrip_and_marks(make) -> None:
    body = letter(P1, P2 + " Tengo 3 años de experiencia como desarrolladora.", P3, P4)
    rep = make().check(body)
    marked = mark_problems(body, rep)
    assert "⟦Tengo 3 años de experiencia como desarrolladora.⟧" in marked.paragraphs[1]
    md = to_markdown(marked, "cabecera", "PROBLEMAS:\n- x")
    back = from_markdown(md)
    assert back == body


def test_first_person_sentence_about_company_is_only_a_warning(make) -> None:
    # Visto en la ejecución real: habla de mí, aunque mencione «vuestro equipo».
    mine = (
        "Esta práctica con control de versiones y frameworks modernos me prepara para "
        "aportar a vuestro equipo de backend, y quiero hacerlo desde el primer día."
    )
    rep = make().check(letter(P1, P2, P3 + " " + mine, P4))
    assert not [v for v in rep.errors if v.text == mine], rep.as_dict()
    # …pero «me parece» es la forma típica de un elogio: sigue siendo error
    praise = "Vuestra apuesta por la sostenibilidad me parece admirable."
    rep = make().check(letter(P1, P2, P3 + " " + praise, P4))
    assert "company_claim" in {v.rule for v in rep.errors if v.text == praise}


@pytest.mark.parametrize(
    ("sentence", "rule"),
    [
        # Visto en la ejecución real: tecnologías de formación atribuidas a un proyecto.
        ("En PadelBook usé Python, Django y pytest para el backend.", "entry_tech"),
        (
            "Usando React y Figma en PadelBook implementé la integridad de datos y la resolución "
            "de conflictos.",
            "novel_claim",
        ),
        (
            "En las prácticas en Hortaliza Digital automaticé la facturación electrónica con "
            "microservicios.",
            "novel_claim",
        ),
    ],
)
def test_claims_about_my_projects(make, sentence, rule) -> None:
    rep = make().check(letter(P1, P2, P3 + " " + sentence, P4))
    assert rule in {v.rule for v in rep.errors if v.text == sentence}, rep.as_dict()


def test_training_only_tech_must_be_presented_as_training(example_cv, aliases) -> None:
    from conftest import load_example_cv

    def mark(d):  # React pasa a ser solo de formación
        for g in d["skills"]:
            for i in g["items"]:
                if i["name"] == "React":
                    i["level"] = "formación"
        d["experience"][0]["bullets"].pop()  # el bullet de React
        d["projects"][0]["bullets"].pop()
        d["projects"][0]["tech"].remove("React")
        d["summary_variants"].pop()

    cv, facts = load_example_cv(aliases, mark)
    src = LetterSources(
        company="Acme Logística",
        title="Desarrollador Junior Python",
        job_text=OFFER,
        tailored=base_from_master(cv, 1, "es", "light"),
    )
    v = LetterValidator(cv, facts, aliases, src)
    bad = "También trabajo con React para el frontend."
    ok = "En el ciclo también estudié React."
    assert "training" in {x.rule for x in v.check(letter(P1, P2, bad, P4)).errors}
    assert "training" not in {x.rule for x in v.check(letter(P1, P2, ok, P4)).violations}


def test_length_tolerance_is_a_warning(make) -> None:
    body = letter(P1, P2, P3, P4)  # 212 palabras
    v = make(min_words=220, max_words=300, length_tolerance=0.1)
    rep = v.check(body)
    assert rep.ok and "length" in rules(rep, "warning")
    assert "length" in rules(make(min_words=240, max_words=300, length_tolerance=0.1).check(body))


def test_education_status_claim(example_cv, aliases) -> None:
    # Visto en la ejecución real: «I am finishing my DAM and expect to graduate in 2026».
    from conftest import load_example_cv

    def ends(value):
        def mutate(d):
            d["education"][0]["end"] = value

        return mutate

    sentence = "Estoy terminando el ciclo de DAW y me interesa empezar cuanto antes."
    found = {}
    for label, end in (("finished", "2025-06"), ("studying", "present")):
        cv, facts = load_example_cv(aliases, ends(end))
        src = LetterSources(
            company="Acme Logística",
            title="Desarrollador Junior Python",
            job_text=OFFER,
            tailored=base_from_master(cv, 1, "es", "light"),
        )
        rep = LetterValidator(cv, facts, aliases, src).check(
            letter(P1, P2, P3 + " " + sentence, P4)
        )
        found[label] = {(v.rule, v.severity) for v in rep.violations if v.text == sentence}
    assert ("education_status", "error") in found["finished"]
    assert not any(r == "education_status" for r, _ in found["studying"])


def test_training_tech_as_experience_next_to_learning_goal(example_cv, aliases) -> None:
    # Visto en la ejecución real: «Although I have not used Node.js yet, my experience with
    # Docker helps me…» (Docker solo de formación).
    from conftest import load_example_cv

    def mark(d):
        for g in d["skills"]:
            for i in g["items"]:
                if i["name"] == "Docker":
                    i["level"] = "formación"
        d["projects"][0]["bullets"][0]["tech"].remove("Docker")
        d["projects"][0]["bullets"][0]["text"] = "Backend en Django con PostgreSQL."
        d["projects"][0]["tech"].remove("Docker")

    cv, facts = load_example_cv(aliases, mark)
    src = LetterSources(
        company="Acme Logística",
        title="Desarrollador Junior Python",
        job_text=OFFER,
        tailored=base_from_master(cv, 1, "es", "light"),
    )
    sentence = "Aunque aún no he usado Kubernetes, mi experiencia con Docker me ayuda."
    rep = LetterValidator(cv, facts, aliases, src).check(letter(P1, P2, P3 + " " + sentence, P4))
    assert "training" in {v.rule for v in rep.errors if v.text == sentence}
