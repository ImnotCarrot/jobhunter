"""Alertas de empleo por IMAP: parseo, lectura de solo lectura, idempotencia y privacidad."""

from __future__ import annotations

import imaplib
from email.message import EmailMessage
from pathlib import Path

import pytest
from conftest import patch_cli
from typer.testing import CliRunner

from jobhunter import cli
from jobhunter.config import AppConfig, MailAlertsConfig, Search
from jobhunter.db.migrate import upgrade_head
from jobhunter.db.session import make_engine, make_sessionmaker
from jobhunter.services.mail_alerts import MailAlertsError, import_alerts
from jobhunter.sources.mail_alerts import LINK_READERS, parse_html, scan_mailbox, to_raw_job

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures" / "mail"
USER, PASSWORD = "persona.privada@example.org", "contrasena-app-secreta"


def _mail(html: str, sender: str = "LinkedIn <jobalerts-noreply@linkedin.com>") -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, USER, "Asunto privado de la alerta"
    m.set_content("texto plano")
    m.add_alternative(html, subtype="html")
    return m.as_bytes()


class FakeIMAP:
    """Servidor IMAP en memoria que registra qué comandos se usan."""

    instances: list[FakeIMAP] = []

    def __init__(self, messages: list[bytes], folder_ok: bool = True, login_ok: bool = True):
        self.messages, self.folder_ok, self.login_ok = messages, folder_ok, login_ok
        self.log: list[tuple] = []
        FakeIMAP.instances.append(self)

    def __call__(self, host: str, port: int) -> FakeIMAP:
        self.log.append(("connect", host, port))
        return self

    def login(self, user, password):
        if not self.login_ok:
            raise imaplib.IMAP4.error(f"[AUTHENTICATIONFAILED] {user} bad credentials")
        self.log.append(("login",))
        return "OK", []

    def select(self, folder, readonly=False):
        self.log.append(("select", folder, readonly))
        return ("OK" if self.folder_ok else "NO"), [b""]

    def search(self, charset, *criteria):
        self.log.append(("search", *criteria))
        return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.messages)))]

    def fetch(self, mid, what):
        self.log.append(("fetch", what))
        return "OK", [(b"1 (BODY[] {1}", self.messages[int(mid) - 1]), b")"]

    def logout(self):
        self.log.append(("logout",))

    def store(self, *a, **k):  # pragma: no cover - no debe llamarse nunca
        raise AssertionError("no se debe modificar el buzón")

    expunge = copy = store


@pytest.fixture
def cfg() -> MailAlertsConfig:
    return MailAlertsConfig(enabled=True, folder="JobAlerts")


# --------------------------------------------------------------------------- parseo


def test_parse_linkedin() -> None:
    jobs = parse_html((FIX / "linkedin_alert.html").read_text(encoding="utf-8"))
    assert [j.title for j in jobs] == ["Desarrollador/a Junior Java", "Junior Python Developer"]
    a, b = jobs
    assert a.url == "https://www.linkedin.com/jobs/view/3901234567"  # sin tracking
    assert (a.company, a.location) == ("Acme Software", "Madrid, España")
    assert (b.company, b.location) == ("Globex", "Remoto")
    assert a.site == "linkedin"


def test_parse_infojobs_dedups_links_and_ignores_noise() -> None:
    jobs = parse_html((FIX / "infojobs_alert.html").read_text(encoding="utf-8"))
    assert len(jobs) == 1
    j = jobs[0]
    assert j.title == "Programador Junior .NET" and j.company == "Initech"
    assert j.location == "Barcelona" and "applicationOrigin" not in j.url


def test_parse_extra_pattern_and_no_links() -> None:
    html = '<a href="https://empleo.example/job/42?utm_source=x">Dev Junior</a><p>Foo SL</p>'
    assert parse_html(html) == []
    (j,) = parse_html(html, [r"empleo\.example/job/\d+"])
    assert j.site == "other" and j.company == "Foo SL"


@pytest.mark.parametrize(("href", "site", "url"), [
    ("https://es.indeed.com/rc/clk/dl?jk=0123456789abcdef&from=ja&tk=zzz", "indeed",
     "https://es.indeed.com/viewjob?jk=0123456789abcdef"),
    ("https://www.tecnoempleo.com/dev-junior-acme/java/rf-7c3a1b7c524c03e86c49?utm_source=a",
     "tecnoempleo", "https://www.tecnoempleo.com/dev-junior-acme/java/rf-7c3a1b7c524c03e86c49"),
])
def test_parse_indeed_and_tecnoempleo(href: str, site: str, url: str) -> None:
    (j,) = parse_html(f'<a href="{href}">Dev Junior</a><p>Foo SL</p><p>Murcia</p>')
    assert (j.site, j.url) == (site, url)
    assert (j.title, j.company, j.location) == ("Dev Junior", "Foo SL", "Murcia")


def test_empty_password_counts_as_missing(monkeypatch) -> None:
    from pydantic import SecretStr

    from jobhunter.services.mail_alerts import credentials

    env = type("E", (), {"imap_user": USER, "imap_password": SecretStr("")})()
    monkeypatch.setattr("jobhunter.services.mail_alerts.load_env", lambda: env)
    with pytest.raises(MailAlertsError, match="JOBHUNTER_IMAP_PASSWORD"):
        credentials()


def test_raw_job_is_deterministic() -> None:
    (j, _) = parse_html((FIX / "linkedin_alert.html").read_text(encoding="utf-8"))
    assert to_raw_job(j) == to_raw_job(j)
    assert to_raw_job(j).source == "manual" and to_raw_job(j).extra["via"] == "email-alert"


# --------------------------------------------------------------------------- IMAP


def test_scan_is_read_only_and_filters_senders(cfg) -> None:
    good = _mail((FIX / "linkedin_alert.html").read_text(encoding="utf-8"))
    other = _mail((FIX / "linkedin_alert.html").read_text(encoding="utf-8"), "Amigo <a@b.com>")
    fake = FakeIMAP([good, other])
    scan = scan_mailbox(cfg, USER, PASSWORD, imap_factory=fake)
    assert scan.messages == 2 and scan.skipped == 1 and len(scan.jobs) == 2
    assert ("select", '"JobAlerts"', True) in fake.log  # readonly
    assert all(e[1] == "(BODY.PEEK[])" for e in fake.log if e[0] == "fetch")
    assert ("logout",) in fake.log


def test_scan_errors_have_no_personal_data(cfg) -> None:
    with pytest.raises(Exception) as bad:
        scan_mailbox(cfg, USER, PASSWORD, imap_factory=FakeIMAP([], login_ok=False))
    assert USER not in str(bad.value) and "aplicación" in str(bad.value)
    with pytest.raises(Exception) as nofolder:
        scan_mailbox(cfg, USER, PASSWORD, imap_factory=FakeIMAP([], folder_ok=False))
    assert "JobAlerts" in str(nofolder.value)


# --------------------------------------------------------------------------- servicio


@pytest.fixture
def sf(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'jh.db').as_posix()}"
    upgrade_head(url, ROOT)
    search = Search(roles_include=["desarrollador", "developer", "programador"])
    monkeypatch.setattr("jobhunter.services.mail_alerts.load_search", lambda: search)
    return make_sessionmaker(make_engine(url))


def _app(cfg) -> AppConfig:
    return AppConfig(mail_alerts=cfg)


def test_import_is_idempotent_and_logs_have_no_pii(sf, cfg, capsys) -> None:
    html = (FIX / "linkedin_alert.html").read_text(encoding="utf-8")
    fake = FakeIMAP([_mail(html), _mail(html)])  # el mismo aviso llega dos veces
    r1 = import_alerts(sf, _app(cfg), imap_factory=fake, creds=(USER, PASSWORD))
    assert (r1.messages, r1.found, r1.new) == (2, 2, 2)
    r2 = import_alerts(sf, _app(cfg), imap_factory=fake, creds=(USER, PASSWORD))
    assert r2.new == 0 and r2.unchanged == 2

    from sqlalchemy import func, select

    from jobhunter.db.models import Job

    with sf() as s:
        assert s.scalar(select(func.count()).select_from(Job)) == 2
        assert {j.source for j in s.scalars(select(Job))} == {"manual"}
    out = capsys.readouterr()
    for secret in (USER, PASSWORD, "Asunto privado", "Acme Software"):
        assert secret not in out.out + out.err


def test_import_requires_enabled_and_credentials(sf, monkeypatch) -> None:
    with pytest.raises(MailAlertsError, match="desactivadas"):
        import_alerts(sf, AppConfig(), creds=(USER, PASSWORD))
    monkeypatch.delenv("JOBHUNTER_IMAP_USER", raising=False)
    monkeypatch.delenv("JOBHUNTER_IMAP_PASSWORD", raising=False)
    no_env = type("E", (), {"imap_user": None, "imap_password": None})()
    monkeypatch.setattr("jobhunter.services.mail_alerts.load_env", lambda: no_env)
    with pytest.raises(MailAlertsError, match="JOBHUNTER_IMAP_USER"):
        import_alerts(sf, AppConfig(mail_alerts=MailAlertsConfig(enabled=True)))


def test_search_now_survives_mail_failure(sf, cfg, monkeypatch) -> None:
    from jobhunter.services import workflow

    monkeypatch.setattr("jobhunter.services.mail_alerts.credentials",
                        lambda: (_ for _ in ()).throw(MailAlertsError("sin credenciales")))
    monkeypatch.setattr(workflow, "fetch_jobs", lambda *a, **k: [])
    monkeypatch.setattr(workflow, "load_profile_data", lambda: object())
    monkeypatch.setattr(workflow, "build_match_context", lambda *a: object())
    monkeypatch.setattr(workflow, "rerank",
                        lambda *a, **k: type("R", (), {"scored": 0})())
    rep = workflow.search_now(sf, _app(cfg), llm=None)
    assert rep.mail_new == 0 and "sin credenciales" in rep.notes[0]


def test_cli_import_mail(sf, cfg, monkeypatch, tmp_path) -> None:
    patch_cli(monkeypatch, "load_app_or_exit", lambda: _app(cfg))
    patch_cli(monkeypatch, "db_or_exit", lambda: sf)
    html = (FIX / "infojobs_alert.html").read_text(encoding="utf-8")
    monkeypatch.setattr("jobhunter.services.mail_alerts.credentials", lambda: (USER, PASSWORD))
    monkeypatch.setattr("jobhunter.sources.mail_alerts.imaplib.IMAP4_SSL", FakeIMAP([_mail(
        html, "InfoJobs <alertas@infojobs.net>")]))
    # scan_mailbox usa el valor por defecto fijado al importar: se pasa por la factoría real
    monkeypatch.setattr("jobhunter.services.mail_alerts.scan_mailbox",
                        lambda c, u, p, **k: scan_mailbox(c, u, p, imap_factory=FakeIMAP([_mail(
                            html, "InfoJobs <alertas@infojobs.net>")])))
    r = CliRunner().invoke(cli.app, ["jobs", "import-mail"])
    assert r.exit_code == 0, r.output
    assert "1 nueva" in r.output


# ------------------------------------------------- formatos reales (2026-12-05), con HTML sintético
# Estructura copiada de correos reales; textos, ids y tokens inventados.


def _indeed_cts(target: str, click: str) -> str:
    import base64
    import gzip
    import json

    blob = gzip.compress(json.dumps({"u": target, "m": {"clickType": click}}).encode())
    return "https://cts.indeed.com/v3/" + base64.urlsafe_b64encode(blob).decode().rstrip("=") + "/x"


def test_parse_indeed_tracking_links_offline() -> None:
    job = _indeed_cts("https://ie.indeed.com/pagead/clk?from=e&jrtk=5-cmh1-1-1k9-0123456789abcdef"
                      "&ad=zz", "viewjob")  # fmt: skip
    noise = _indeed_cts("https://match.indeed.com/invitations/not-interested?tk=1", "other")
    prof = _indeed_cts("https://profile.indeed.com?from=e", "profile")
    html = f"""<p>Web Developer en Ejemplo SL</p>
      <a href="{job}">Ver empleo</a><a href="{noise}">Coincidencia errónea</a>
      <a href="{job}">Junior Web Developer</a><p>Ejemplo SL</p><p>Murcia, Murcia</p>
      <p>Salario</p><a href="{job}">Más información</a><a href="{prof}">Editar perfil</a>"""
    (j,) = parse_html(html)
    assert (j.site, j.title, j.company, j.location) == (
        "indeed", "Junior Web Developer", "Ejemplo SL", "Murcia, Murcia")
    assert j.url == "https://ie.indeed.com/viewjob?jk=0123456789abcdef"


def _jwt(payload: dict) -> str:
    import base64
    import json

    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'typ': 'JWT', 'alg': 'HS256'})}.{enc(payload)}.firma-falsa"


def test_parse_tecnoempleo_tracking_keeps_public_url_never_token() -> None:
    cards = ""
    for i, title in enumerate(("Programador/a Java Junior", "Desarrollador/a Python")):
        dest = f"https://www.tecnoempleo.com/puesto-{i}-empresa/java/rf-00000000000{i}abcdef"
        cid = _jwt({"dest": dest, "inner_jwt": "secreto", "exp": 1})
        cards += (f'<a href="https://www.tecnoempleo.com/tracking.php?cid={cid}">{title}</a>'
                  f"<p>Empresa {i} - 100% remoto Nueva</p><p>JAVA, SPRING | Jorn. completa</p>")
    more = '<a href="https://www.tecnoempleo.com/busqueda-empleo.php">Ver más</a>'
    jobs = parse_html(cards + more)
    assert [j.title for j in jobs] == ["Programador/a Java Junior", "Desarrollador/a Python"]
    a = jobs[0]
    assert (a.company, a.location, a.details) == (
        "Empresa 0", "100% remoto", "JAVA, SPRING | Jorn. completa")
    assert a.url.endswith("/rf-000000000000abcdef") and "cid=" not in a.url
    raw = to_raw_job(a)
    assert "JAVA, SPRING" in raw.description_text
    assert raw.location == "100% remoto, España" and raw.country_code == "ES"
    bad = _jwt({"dest": "https://otra-web.example/x"})
    assert parse_html(f'<a href="https://www.tecnoempleo.com/tracking.php?cid={bad}">X</a>') == []


def test_parse_glassdoor_cards() -> None:
    def card(i: int, company: str, title: str, place: str) -> str:
        return (f'<a href="https://www.glassdoor.es/partner/jobListing.htm?pos=1&jobListingId={i}'
                f'&utm_source=x"><table><tr><td><img src="l.png"></td><td><span><span>{company}'
                f"</span><span> 3.7 ★</span></span></td></tr></table><table><tr><td><p>{title}</p>"
                f"</td></tr></table><table><tr><td><p>{place}</p></td></tr></table><table><tr><td>"
                "<p>22 mil € - 32 mil €</p></td></tr></table></a>")  # fmt: skip

    jobs = parse_html(card(101, "EjemploSoft", "Software Integrator", "Murcia")
                      + card(102, "Otra", "Junior Developer", "Remoto")
                      + '<a href="https://www.glassdoor.es/Empleo/x.htm">Ver más</a>')  # fmt: skip
    assert [(j.title, j.company, j.location) for j in jobs] == [
        ("Software Integrator", "EjemploSoft", "Murcia"), ("Junior Developer", "Otra", "Remoto")]
    assert jobs[0].url == "https://www.glassdoor.es/partner/jobListing.htm?jobListingId=101"


def test_each_site_has_its_own_link_reader() -> None:
    """Un enlace de oferta por web, y cada uno lo reconoce solo su lector."""
    te = "https://www.tecnoempleo.com/puesto-x/java/rf-0123456789abcdef"
    links = {
        "_indeed_tracking": _indeed_cts("https://es.indeed.com/viewjob?jk=0123456789abcdef",
                                        "viewjob"),
        "_tecnoempleo_tracking": "https://www.tecnoempleo.com/tracking.php?cid="
                                 + _jwt({"dest": te}),
        "_glassdoor": "https://www.glassdoor.es/partner/jobListing.htm?jobListingId=42",
        "_linkedin": "https://www.linkedin.com/comm/jobs/view/1234567890/?trk=x",
        "_infojobs": "https://www.infojobs.net/madrid/dev/of-i0123456789abcdef",
        "_tecnoempleo": te,
        "_indeed": "https://es.indeed.com/rc/clk?jk=0123456789abcdef&from=ja",
    }  # fmt: skip
    assert [r.__name__ for r in LINK_READERS] == list(links)
    for name, href in links.items():
        hits = [r.__name__ for r in LINK_READERS if r(href)]
        assert hits[0] == name, (name, hits)
