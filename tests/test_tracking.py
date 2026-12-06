from datetime import UTC, datetime, timedelta

import pytest

from jobhunter.db.models import (
    Application,
    ApplicationState,
    Document,
    DocumentKind,
    Job,
    RemoteType,
    Seniority,
    UserFeedback,
)
from jobhunter.services import tracking as t

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def _job(i: int, **kw) -> Job:
    data = dict(
        source="greenhouse", external_id=str(i), url=f"https://x/{i}", title=f"Dev {i}",
        company="ACME", first_seen_at=NOW - timedelta(days=i), seniority=Seniority.JUNIOR,
        remote_type=RemoteType.REMOTE, score=50.0 + i,
        score_breakdown={"excluded": [], "score": 50.0 + i},
    )  # fmt: skip
    data.update(kw)
    return Job(**data)


def _doc(job_id: int, kind: DocumentKind, version: int, pdf: str | None = "x.pdf") -> Document:
    return Document(job_id=job_id, kind=kind, version=version, path_pdf=pdf,
                    validator_report={"ok": True, "errors": [], "warnings": []})  # fmt: skip


@pytest.fixture
def sf(sqlite_sessionmaker):
    with sqlite_sessionmaker() as s:
        s.add_all([
            _job(1),
            _job(2, company="Globex", source="lever", seniority=Seniority.UNKNOWN,
                 remote_type=RemoteType.HYBRID),
            _job(3, score=None, score_breakdown=None),
            _job(4, score_breakdown={"excluded": ["senior"]}),
            _job(5, user_feedback=UserFeedback.DISLIKE),
            _job(6, is_relevant=False),
            _job(7, duplicate_of_id=None, is_active=False),
        ])  # fmt: skip
        s.commit()
    return sqlite_sessionmaker


def ids(rows) -> list[int]:
    return [r.job_id for r in rows]


def test_inbox_default_order_and_hidden(sf) -> None:
    # excluidas por el ranking, dislike, irrelevantes e inactivas fuera; sin score al final
    assert ids(t.inbox(sf)) == [2, 1, 3]


def test_inbox_filters(sf) -> None:
    assert ids(t.inbox(sf, t.InboxFilters(sources=["lever"]))) == [2]
    assert ids(t.inbox(sf, t.InboxFilters(seniority=["junior"]))) == [1, 3]
    assert ids(t.inbox(sf, t.InboxFilters(remote=["hybrid"]))) == [2]
    assert ids(t.inbox(sf, t.InboxFilters(company="glob"))) == [2]
    assert ids(t.inbox(sf, t.InboxFilters(since=NOW - timedelta(days=1, hours=1)))) == [1]
    assert 4 in ids(t.inbox(sf, t.InboxFilters(include_excluded=True)))
    assert 5 in ids(t.inbox(sf, t.InboxFilters(include_disliked=True)))


def test_inbox_state_filter_and_discarded(sf) -> None:
    t.set_state(sf, 1, "interesting")
    t.set_state(sf, 2, "discarded")
    assert ids(t.inbox(sf)) == [1, 3]
    assert ids(t.inbox(sf, t.InboxFilters(states=["interesting"]))) == [1]
    assert ids(t.inbox(sf, t.InboxFilters(states=["new"]))) == [3]
    assert ids(t.inbox(sf, t.InboxFilters(states=["discarded"]))) == [2]


def test_count_new_since(sf) -> None:
    assert t.count_new_since(sf, None) == 0
    # 1, 2, 3, 4, 5 son relevantes y activas; 4 y 5 se cuentan (son nuevas aunque no salgan)
    assert t.count_new_since(sf, NOW - timedelta(days=2, hours=1)) == 2


def test_ready_requires_cv_and_letter(sf) -> None:
    with pytest.raises(t.TrackingError, match="CV adaptado y la carta"):
        t.set_state(sf, 1, "ready")
    with sf() as s:
        s.add(_doc(1, DocumentKind.CV, 1))
        s.add(_doc(1, DocumentKind.LETTER, 1, pdf=None))  # carta bloqueada, sin PDF
        s.commit()
    with pytest.raises(t.TrackingError, match="la carta"):
        t.set_state(sf, 1, "ready")
    with sf() as s:
        s.add(_doc(1, DocumentKind.LETTER, 2))
        s.commit()
    assert t.set_state(sf, 1, "ready") == "ready"


def test_mark_preparing_only_from_early_states(sf) -> None:
    assert t.mark_preparing(sf, 1) == "preparing"
    t.set_state(sf, 2, "applied")
    assert t.mark_preparing(sf, 2) == "applied"


def test_applied_freezes_versions_and_stale(sf) -> None:
    with sf() as s:
        s.add_all([_doc(1, DocumentKind.CV, 1), _doc(1, DocumentKind.CV, 2),
                   _doc(1, DocumentKind.LETTER, 1)])  # fmt: skip
        s.commit()
    t.set_state(sf, 1, "applied", now=NOW - timedelta(days=15))
    with sf() as s:  # una versión posterior no cambia lo enviado
        s.add(_doc(1, DocumentKind.CV, 3))
        s.commit()
    t.set_state(sf, 2, "applied", now=NOW - timedelta(days=2))
    rows = {r.job_id: r for r in t.list_applications(sf, stale_days=10, now=NOW)}
    r1 = rows[1]
    assert r1.sent_cv.version == 2 and r1.cv.version == 3 and r1.sent_letter.version == 1
    assert r1.applied_at is not None and r1.stale
    assert not rows[2].stale and rows[2].sent_cv is None


def test_notes_and_detail(sf) -> None:
    t.set_notes(sf, 1, "Hablar con Ana")
    d = t.job_detail(sf, 1)
    assert d.notes == "Hablar con Ana" and d.state == "new" and d.breakdown is not None
    with sf() as s:
        assert s.query(Application).count() == 1
    with pytest.raises(t.TrackingError):
        t.job_detail(sf, 999)


def test_list_applications_state_filter(sf) -> None:
    t.set_state(sf, 1, "interview")
    t.set_state(sf, 2, "rejected")
    rows = t.list_applications(sf, stale_days=10, states=["interview"])
    assert ids(rows) == [1]
    assert t.STATE_LABELS[ApplicationState.INTERVIEW] == "Entrevista"


def test_mark_viewed_only_from_new(sf) -> None:
    assert t.mark_viewed(sf, 1) is True
    assert t.job_detail(sf, 1).state == "viewed"
    assert t.mark_viewed(sf, 1) is False  # ya vista
    t.set_state(sf, 2, "interesting")
    assert t.mark_viewed(sf, 2) is False  # no pisa un estado elegido
    assert t.job_detail(sf, 2).state == "interesting"
    assert 1 not in ids(t.list_applications(sf, stale_days=10))
    assert 1 not in ids(t.inbox(sf, t.InboxFilters(states=["new"])))
    assert 1 in ids(t.inbox(sf, t.InboxFilters(states=["viewed"])))
