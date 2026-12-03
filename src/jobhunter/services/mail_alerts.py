"""Importar mis alertas de empleo del buzón (IMAP, solo lectura) a la fuente Manual."""

from __future__ import annotations

import imaplib
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session, sessionmaker

from jobhunter.config import AppConfig, load_env
from jobhunter.log import get_logger
from jobhunter.pipeline.collect import Collector
from jobhunter.services.jobs import load_search
from jobhunter.sources.base import SourceError
from jobhunter.sources.mail_alerts import scan_mailbox, to_raw_job, unique_jobs

log = get_logger("mail_alerts")


class MailAlertsError(Exception):
    """Falta configuración o falla el buzón; el mensaje dice qué hacer (sin datos personales)."""


@dataclass
class MailImportResult:
    messages: int = 0
    found: int = 0
    new: int = 0
    unchanged: int = 0
    duplicates: int = 0
    skipped_messages: int = 0
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"{self.messages} correo(s) leídos, {self.found} oferta(s) en alertas, "
                f"{self.new} nueva(s), {self.unchanged + self.duplicates} ya conocida(s)")


def credentials() -> tuple[str, str]:
    env = load_env()
    if not env.imap_user or not env.imap_password or not env.imap_password.get_secret_value():
        raise MailAlertsError(
            "Faltan JOBHUNTER_IMAP_USER y JOBHUNTER_IMAP_PASSWORD en .env (contraseña de "
            "aplicación, no la principal)."
        )
    return env.imap_user, env.imap_password.get_secret_value()


def import_alerts(
    sf: sessionmaker[Session],
    app_cfg: AppConfig,
    *,
    imap_factory: Callable[[str, int], imaplib.IMAP4] | None = None,
    creds: tuple[str, str] | None = None,
    force: bool = False,
) -> MailImportResult:
    """Lee la carpeta configurada y da de alta las ofertas. Idempotente: reejecutar no duplica.

    `force` ignora `mail_alerts.enabled` (la CLI explícita lo usa; «Buscar ahora» no).
    """
    cfg = app_cfg.mail_alerts
    if not (cfg.enabled or force):
        raise MailAlertsError("Las alertas por email están desactivadas (mail_alerts.enabled).")
    user, password = creds or credentials()
    kwargs = {"imap_factory": imap_factory} if imap_factory else {}
    try:
        scan = scan_mailbox(cfg, user, password, **kwargs)
    except SourceError as exc:
        raise MailAlertsError(str(exc)) from None
    jobs = list(unique_jobs(scan.jobs))
    res = MailImportResult(messages=scan.messages, found=len(jobs),
                           skipped_messages=scan.skipped)  # fmt: skip
    if jobs:
        counts = Collector(sf, app_cfg, load_search()).add_manual_batch(
            [to_raw_job(j) for j in jobs]
        )
        res.new = counts["new"]
        res.duplicates = counts["duplicate"]
        res.unchanged = counts["unchanged"] + counts["updated"]
    # Solo contadores: nada del contenido del correo llega al log.
    log.info("mail alerts imported", messages=res.messages, found=res.found, new=res.new)
    return res
