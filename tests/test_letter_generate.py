"""letter/generate.py con FakeLLMClient: borrador → crítica → revisión, reintentos y fallos."""

import re

import pytest
from test_letter_validate import GREETING, OFFER, P1, P2, P3, P4, SIGN

from jobhunter.config import DEFAULT_BANNED_PHRASES
from jobhunter.cv.tailor import JobInfo
from jobhunter.cv.tailored import base_from_master
from jobhunter.letter.generate import (
    TASK_CRITIQUE,
    TASK_DRAFT,
    TASK_REVISE,
    LetterContext,
    LetterGenerationError,
    LetterOptions,
    generate_letter,
)
from jobhunter.letter.validate import LetterRules, LetterSources, LetterValidator
from jobhunter.llm.errors import OllamaUnavailableError
from jobhunter.llm.fake import FakeLLMClient

GOOD = {"greeting": GREETING, "paragraphs": [P1, P2, P3, P4], "sign_off": SIGN}
INVENTED = "Acme Logística es líder del sector y fue fundada en 2010."
BAD = {**GOOD, "paragraphs": [P1 + " " + INVENTED, P2, P3, P4]}
NOTE = "Conocí al equipo en la feria de empleo de la UPV."
VOICE = '## Tono\nDirecto y sobrio.\n## Cosas que nunca diría\n- "sinergias"\n'


@pytest.fixture
def setup(example_cv, aliases):
    cv, facts = example_cv
    tcv = base_from_master(cv, 1, "es", "light")
    job = JobInfo(1, "Desarrollador Junior Python", "Acme Logística", OFFER)

    def run(responses, *, retries=2, note=NOTE):
        src = LetterSources(company=job.company, title=job.title, job_text=OFFER, note=note,
                            tailored=tcv, offer_terms=["Kubernetes", "AWS"])  # fmt: skip
        v = LetterValidator(cv, facts, aliases, src,
                            LetterRules(banned_phrases=tuple(DEFAULT_BANNED_PHRASES)))
        ctx = LetterContext(job=job, lang="es", tailored=tcv, voice=VOICE, note=note,
                            tone="cercano", missing=["Kubernetes", "AWS"],
                            banned=list(DEFAULT_BANNED_PHRASES))  # fmt: skip
        fake = FakeLLMClient(responses=responses)
        res = generate_letter(ctx, fake, v, LetterOptions(max_retries=retries))
        return res, fake

    return run


def test_pipeline_draft_critique_revise(setup) -> None:
    res, fake = setup({
        TASK_DRAFT: BAD,
        TASK_CRITIQUE: {"issues": [{"quote": INVENTED, "problem": "dato inventado",
                                    "fix": "quítalo"}]},
        TASK_REVISE: GOOD,
    })  # fmt: skip
    assert [c.task for c in fake.calls] == [TASK_DRAFT, TASK_CRITIQUE, TASK_REVISE]
    assert res.report.ok
    assert res.body.paragraphs[0] == P1
    assert res.llm_calls == 3
    assert res.stages[0].errors  # el borrador tenía errores
    # la crítica recibe el informe del validador; la revisión, la crítica
    crit_user = fake.calls[1].user
    assert "company_claim" in crit_user and INVENTED in crit_user
    assert "dato inventado" in fake.calls[2].user


def test_prompts_contain_offer_note_voice_and_tailored_cv(setup) -> None:
    _, fake = setup({TASK_DRAFT: GOOD, TASK_CRITIQUE: {"issues": []}, TASK_REVISE: GOOD})
    draft = fake.calls[0]
    assert "Desarrollador Junior Python" in draft.system and "Acme Logística" in draft.system
    assert "Directo y sobrio" in draft.system  # voz
    assert "sinergias" in draft.system  # clichés prohibidos
    assert "cercano" in draft.system  # tono
    assert "seguimiento de envíos" in draft.user  # oferta
    assert NOTE in draft.user
    assert "PadelBook" in draft.user and "pytest" in draft.user  # CV adaptado
    assert "Kubernetes" in draft.user.split("<no_lo_tiene>")[1]
    assert draft.temperature == 0.6


def test_retry_with_validator_feedback(setup) -> None:
    seen = []

    def revise(system, user):
        seen.append(user)
        return BAD if len(seen) == 1 else GOOD

    res, fake = setup({TASK_DRAFT: BAD, TASK_CRITIQUE: {"issues": []}, TASK_REVISE: revise})
    assert res.report.ok
    assert len(seen) == 2
    assert "Del verificador automático" in seen[1] and "company_claim" in seen[1]
    assert [s.stage for s in res.stages] == ["draft", "revise", "retry"]


def test_retries_exhausted_returns_best_and_flags(setup) -> None:
    res, fake = setup({TASK_DRAFT: BAD, TASK_CRITIQUE: {"issues": []}, TASK_REVISE: BAD},
                      retries=1)  # fmt: skip
    assert not res.report.ok
    assert sum(c.task == TASK_REVISE for c in fake.calls) == 2
    assert any(v.text == INVENTED for v in res.report.errors)
    assert any("no pasa la validación" in n for n in res.notes)


def test_critique_failure_is_not_fatal(setup) -> None:
    def boom(system, user):
        raise OllamaUnavailableError("http://localhost:11434")

    res, _ = setup({TASK_DRAFT: BAD, TASK_CRITIQUE: boom, TASK_REVISE: GOOD})
    assert res.report.ok
    assert any("Autocrítica no disponible" in n for n in res.notes)


def test_draft_failure_raises(setup) -> None:
    def boom(system, user):
        raise OllamaUnavailableError("http://localhost:11434")

    with pytest.raises(LetterGenerationError, match="borrador"):
        setup({TASK_DRAFT: boom})


def test_valid_draft_is_kept_when_revision_breaks_it(setup) -> None:
    # Visto en la ejecución real: el borrador pasaba y la revisión lo estropeó.
    res, fake = setup({TASK_DRAFT: GOOD, TASK_CRITIQUE: {"issues": []}, TASK_REVISE: BAD})
    assert res.report.ok and res.body.paragraphs[0] == P1
    assert sum(c.task == TASK_REVISE for c in fake.calls) == 1
    assert any("se mantiene la versión anterior" in n for n in res.notes)


def test_revise_prompt_gets_word_count(setup) -> None:
    _, fake = setup({TASK_DRAFT: BAD, TASK_CRITIQUE: {"issues": []}, TASK_REVISE: GOOD})
    rev = next(c for c in fake.calls if c.task == TASK_REVISE)
    assert re.search(r"La carta actual tiene [0-9]+ palabras", rev.user) and "unas 250" in rev.user
