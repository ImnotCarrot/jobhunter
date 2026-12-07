"""Completar descripciones recortadas con el texto copiado del navegador."""

import pytest
from PySide6.QtGui import QGuiApplication
from sqlalchemy import select

from jobhunter.config import AppConfig, Search
from jobhunter.db.models import Job, Seniority
from jobhunter.pipeline.collect import Collector
from jobhunter.pipeline.complete import CompletionError, extract_full_description
from jobhunter.pipeline.normalize import is_truncated, normalize
from jobhunter.services.jobs import complete_description
from jobhunter.sources.base import RawJob
from jobhunter.ui.views.job_detail import JobDetailView

INTRO = (
    "Somos una empresa de software a medida y buscamos una persona desarrolladora para el "
    "equipo de producto, con ganas de aprender Java y Spring Boot en proyectos reales."
)
SNIPPET = INTRO[:150] + "…"
REST = (
    "Requisitos\n• Formación en desarrollo de aplicaciones.\n• Se requieren 5 años de "
    "experiencia con Java.\nOfrecemos horario flexible y formación continua."
)
PAGE = (
    "Inicio\nBuscar empleo\nDesarrollador Java\nMadrid\n"
    f"{INTRO}\n{REST}\nOfertas similares\nDesarrollador PHP en otra empresa"
)


def raw(description: str = SNIPPET, **extra) -> RawJob:
    return RawJob(source="adzuna", external_id="1", url="https://example.com/ad/1",
                  title="Desarrollador Java", company="Acme", location="Madrid, España",
                  description_text=description,
                  extra={"truncated_description": True, **extra})  # fmt: skip


def test_extract_keeps_only_the_offer() -> None:
    out = extract_full_description(PAGE, SNIPPET, "Desarrollador Java")
    assert out.startswith("Somos una empresa") and out.endswith("formación continua.")


@pytest.mark.parametrize("middle", ["", "Estadísticas para este empleo\nSalarios\n"])
def test_extract_cuts_adzuna_page_tail(middle: str) -> None:
    tail = (f"Inscribirse en esta oferta\n{middle}"
            "Recibir ofertas similares por correo electrónico\ntu.nombre@email.com")  # fmt: skip
    out = extract_full_description(f"{INTRO}\n{REST}\n\n{tail}", SNIPPET, "x")
    assert out.endswith("formación continua.")


@pytest.mark.parametrize(("page", "first"), [(PAGE, "Desarrollador Java"),
                                             (f"{INTRO}\n{REST}", "Somos una")])  # fmt: skip
def test_extract_keeps_what_precedes_a_middle_fragment(page: str, first: str) -> None:
    out = extract_full_description(page, f"...{INTRO[60:]}...", "Desarrollador Java")
    assert out.startswith(first) and "Somos una empresa" in out
    assert out.endswith("formación continua.")


def test_extract_ignores_accents_and_spacing() -> None:
    copied = PAGE.replace("desarrolladora", "Desarrolladora").replace(" a medida", "\n  a médida")
    assert extract_full_description(copied, SNIPPET, "x").startswith("Somos una empresa")


def test_extract_rejects_another_offer_unless_forced() -> None:
    other = "Se busca persona administrativa para gestionar facturas y atender llamadas. " * 5
    with pytest.raises(CompletionError) as exc:
        extract_full_description(other, SNIPPET, "Desarrollador Java")
    assert exc.value.mismatch
    assert extract_full_description(other, SNIPPET, "x", force=True).startswith("Se busca")


@pytest.mark.parametrize("force", [False, True])
def test_extract_rejects_the_snippet_alone(force: bool) -> None:
    with pytest.raises(CompletionError):
        extract_full_description(SNIPPET, SNIPPET, "Desarrollador Java", force=force)


def test_extract_without_snippet_needs_the_title() -> None:
    assert extract_full_description(PAGE, "", "Desarrollador Java").startswith("Desarrollador Java")
    with pytest.raises(CompletionError):
        extract_full_description(PAGE, "", "Ingeniero de datos")


def test_completion_reclassifies_and_survives_refetch(sqlite_sessionmaker) -> None:
    sf, cfg = sqlite_sessionmaker, AppConfig()
    collector = Collector(sf, cfg, Search())
    with sf() as s:
        job_id = collector.upsert(s, raw()).job.id
        s.commit()

    assert complete_description(sf, cfg, job_id, PAGE, dry_run=True).chars_after > len(SNIPPET)
    with sf() as s:
        assert s.get(Job, job_id).description_text == SNIPPET  # dry_run no guarda

    res = complete_description(sf, cfg, job_id, PAGE)
    assert res.seniority == Seniority.SENIOR.value  # los 5 años solo estaban en la completa

    for _ in range(2):  # la fuente vuelve a traer el recorte
        with sf() as s:
            assert collector.upsert(s, raw()).kind == "unchanged"
            s.commit()
    with sf() as s:
        job = s.scalars(select(Job)).one()
        assert "5 años" in job.description_text and job.seniority is Seniority.SENIOR
        assert job.source_meta["completed_description"]
        assert "truncated_description" not in job.source_meta


def test_detail_completes_from_clipboard(ui_env, monkeypatch) -> None:
    with ui_env.sf() as s:
        job = s.get(Job, 1)
        job.description_text, job.source_meta = SNIPPET, {"truncated_description": True}
        s.commit()
    saved: list[tuple[int, bool]] = []
    monkeypatch.setattr("jobhunter.ui.actions.complete_description",
                        lambda ctx, jid, text, force=False, on_finish=None:
                        saved.append((jid, force)))  # fmt: skip
    v = JobDetailView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.load(2)
    assert v.complete_bar.isHidden()
    v.load(1)
    bar = v.complete_bar
    assert not bar.isHidden() and not bar.armed
    bar.auto()  # sin escritorio automatizable queda a la espera de la copia
    assert bar.armed

    clipboard = QGuiApplication.clipboard()
    clipboard.setText("Un texto cualquiera que no tiene nada que ver con la oferta. " * 4)
    ui_env.qtbot.waitUntil(lambda: "Sigo esperando" in bar.message.text(), timeout=2000)
    assert not saved and not bar.b_force.isHidden()
    clipboard.setText(PAGE)
    ui_env.qtbot.waitUntil(lambda: saved == [(1, False)], timeout=2000)
    assert not bar.armed

    saved.clear()
    bar.auto()
    assert not bar.armed  # ya se está guardando: no se repite
    bar._saving.clear()
    bar.auto()
    v.load(2)  # cambiar de oferta deja de escuchar
    assert not bar.armed


@pytest.mark.parametrize(("source", "text", "expected"), [
    ("adzuna", "Oferta corta y entera.", False),
    ("adzuna", "x" * 492 + " …", True),
    ("adzuna", "x" * 500, True),
    ("adzuna", "Final de la oferta. J-18808-Ljbffr", False),
    ("adzuna", "", True),
    ("jooble", "Un fragmento...", True),
])  # fmt: skip
def test_is_truncated(source: str, text: str, expected: bool) -> None:
    assert is_truncated(source, text, {"truncated_description": True}) is expected


@pytest.mark.parametrize("key", ["#J-18808-Ljbffr", "J-18808-Ljbffr", "J-188…", "J-18808-Ljbf…"])
def test_tracking_key_is_not_collected(key: str) -> None:
    job = normalize(raw(f"{INTRO} {key}"))
    assert job.description_text == INTRO
    assert not is_truncated(job.source, job.description_text, job.extra)


def test_extract_accepts_offer_ending_in_tracking_key() -> None:
    page = f"Inicio\n{INTRO}\n\n#J-18808-Ljbffr\nInscribirse en esta oferta"
    assert extract_full_description(page, f"{INTRO} …", "x") == INTRO


def test_reclassify_cleans_stored_keys(sqlite_sessionmaker) -> None:
    sf = sqlite_sessionmaker
    collector = Collector(sf, AppConfig(), Search())
    with sf() as s:
        job = collector.upsert(s, raw()).job
        job.description_text = f"{INTRO} J-18808-Ljbffr"
        s.commit()
    assert collector.reclassify_all()["cleaned"] == 1
    with sf() as s:
        assert s.scalars(select(Job)).one().description_text == INTRO


# ------------------------------------------------- alertas de correo (2026-12-07)

ALERT_PAGE = (
    "Tecnoempleo\nBuscar ofertas\nDesarrollador Java Junior\nAcme · Murcia\n"
    f"{INTRO}\n{REST}\nOfertas similares\nOtra oferta"
)


def _alert_raw():
    from jobhunter.sources.mail_alerts import AlertJob, to_raw_job

    return to_raw_job(AlertJob("tecnoempleo", "Desarrollador Java Junior", "Acme",
                               "https://www.tecnoempleo.com/x/rf-0123456789abcdef", "Murcia"))


def test_email_alert_jobs_are_truncated_until_completed() -> None:
    r = _alert_raw()
    assert r.extra["truncated_description"]
    # las guardadas antes del cambio solo tienen `via`
    assert is_truncated("manual", r.description_text, {"via": "email-alert"})
    assert not is_truncated("manual", "Oferta pegada a mano completa.", None)
    assert not is_truncated("manual", "x", {"via": "email-alert", "completed_description": True})


def test_email_alert_completes_by_title_and_survives_reimport(sqlite_sessionmaker) -> None:
    sf, cfg = sqlite_sessionmaker, AppConfig()
    collector = Collector(sf, cfg, Search())
    with sf() as s:
        job_id = collector.upsert(s, _alert_raw()).job.id
        s.commit()
    # el resumen del correo lo escribimos nosotros: no está en la página, se reconoce el puesto
    res = complete_description(sf, cfg, job_id, ALERT_PAGE)
    assert res.seniority == Seniority.SENIOR.value
    with sf() as s:
        assert collector.upsert(s, _alert_raw()).kind == "unchanged"  # el correo sigue ahí
        s.commit()
    with sf() as s:
        job = s.get(Job, job_id)
        assert "5 años" in job.description_text
        assert not is_truncated(job.source, job.description_text, job.source_meta)
    with pytest.raises(CompletionError):  # otra oferta distinta no vale
        complete_description(sf, cfg, job_id, "Otra cosa sin el puesto. " * 20)


def test_manual_copy_sites() -> None:
    from jobhunter.sources.manual import allows_autocapture

    assert allows_autocapture("https://www.adzuna.es/details/123")
    for url in ("https://www.tecnoempleo.com/x/rf-0123456789abcdef", "https://es.indeed.com/viewjob",
                "https://www.infojobs.net/x/of-i0123456789", "https://jooble.org/desc/1", ""):
        assert not allows_autocapture(url)


def test_detail_tecnoempleo_waits_for_manual_copy(ui_env) -> None:
    with ui_env.sf() as s:
        job = s.get(Job, 1)
        job.url = "https://www.tecnoempleo.com/x/rf-0123456789abcdef"
        job.source, job.source_meta = "manual", {"via": "email-alert"}
        s.commit()
    v = JobDetailView(ui_env.ctx)
    ui_env.qtbot.addWidget(v)
    v.load(1)
    bar = v.complete_bar
    bar.desktop = object()  # aunque haya escritorio automatizable, no se teclea en Tecnoempleo
    bar.auto()
    assert bar.capture is None and bar.armed
    assert "no se puede completar sola" in bar.message.text()
    bar.stop()
