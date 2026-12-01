"""Resumen diario: servicio de datos, regla de «toca avisar» y bandeja del sistema."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QSystemTrayIcon

from jobhunter.config import AppConfig, NotificationsConfig
from jobhunter.db.base import utcnow
from jobhunter.db.migrate import upgrade_head
from jobhunter.db.models import Job
from jobhunter.db.session import make_engine, make_sessionmaker
from jobhunter.services.digest import Digest, DigestItem, build_digest
from jobhunter.ui.notifier import Notifier, digest_due, parse_hhmm

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def sf(tmp_path):
    url = f"sqlite:///{(tmp_path / 'jh.db').as_posix()}"
    upgrade_head(url, ROOT)
    return make_sessionmaker(make_engine(url))


def _job(s, n: int, score: float | None, *, hours_ago: float = 1, relevant: bool = True) -> None:
    s.add(Job(source="manual", external_id=str(n), url=f"https://x/{n}", title=f"Dev Junior {n}",
              company=f"Co{n}", is_relevant=relevant, score=score,
              first_seen_at=utcnow() - timedelta(hours=hours_ago), last_seen_at=utcnow()))


def test_build_digest_counts_and_orders(sf) -> None:
    with sf() as s:
        _job(s, 1, 40)
        _job(s, 2, 80)
        _job(s, 3, 60)
        _job(s, 4, 90, hours_ago=48)  # vieja: fuera de la ventana de 24 h
        _job(s, 5, 95, relevant=False)  # no relevante
        s.commit()
    d = build_digest(sf)
    assert d.count == 3
    assert [i.title for i in d.top] == ["Dev Junior 2", "Dev Junior 3", "Dev Junior 1"]
    assert d.top_job_id == d.top[0].job_id and "Co2" in d.message
    assert d.title == "JobHunter: 3 ofertas nuevas"


def test_empty_digest(sf) -> None:
    d = build_digest(sf)
    assert d.is_empty and d.top_job_id is None and d.message == "Sin novedades."


def test_digest_due_rule() -> None:
    at = parse_hhmm("09:00")
    morning = datetime(2026, 12, 2, 8, 0).astimezone()
    later = datetime(2026, 12, 2, 9, 30).astimezone()
    assert not digest_due(morning, at, None)
    assert digest_due(later, at, None)
    assert digest_due(later, at, later - timedelta(days=1))
    assert not digest_due(later, at, later - timedelta(minutes=5))  # ya mostrado hoy


def test_notifications_config_validates_time() -> None:
    assert NotificationsConfig(time="9:05").time == "09:05"
    with pytest.raises(ValueError):
        NotificationsConfig(time="25:00")


class _Backend:
    def __init__(self, digest: Digest, enabled: bool = True) -> None:
        self.app_cfg = AppConfig(notifications=NotificationsConfig(daily_digest=enabled))
        self._digest = digest
        self.calls: list[object] = []

    def digest(self, since=None):
        self.calls.append(since)
        return self._digest


def _ctx(tmp_path, backend):
    from types import SimpleNamespace

    return SimpleNamespace(backend=backend,
                           settings=QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))


def test_notifier_shows_once_and_opens_top_job(qtbot, tmp_path, monkeypatch) -> None:
    d = Digest(count=2, top=[DigestItem(7, "Dev Junior", "Acme", 81.0)])
    be = _Backend(d)
    opened: list[int | None] = []
    shown: list[tuple] = []
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "showMessage",
                        lambda self, title, msg, icon, ms: shown.append((title, msg)))
    n = Notifier(_ctx(tmp_path, be), open_job=opened.append)
    n.cfg.time = "00:00"  # ya pasó la hora de hoy
    assert n.start()
    assert len(shown) == 1 and "2 ofertas nuevas" in shown[0][0] and "Acme" in shown[0][1]
    assert n.check() is False and len(shown) == 1  # no se repite el mismo día
    n.tray.messageClicked.emit()
    assert opened == [7]


def test_notifier_disabled_or_no_tray(qtbot, tmp_path, monkeypatch) -> None:
    be = _Backend(Digest(count=0), enabled=False)
    assert Notifier(_ctx(tmp_path, be), open_job=lambda j: None).start() is False
    be = _Backend(Digest(count=0), enabled=True)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    assert Notifier(_ctx(tmp_path, be), open_job=lambda j: None).start() is False


def test_notifier_silent_without_news(qtbot, tmp_path, monkeypatch) -> None:
    shown: list[tuple] = []
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *a: shown.append(a))
    n = Notifier(_ctx(tmp_path, _Backend(Digest(count=0))), open_job=lambda j: None)
    n.cfg.time = "00:00"
    n.start()
    assert shown == []
    assert n.show_digest(force=True) and len(shown) == 1  # a mano sí avisa
