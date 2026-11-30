from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from jobhunter.db import Base, make_engine, make_sessionmaker
from jobhunter.db.migrate import alembic_config, current_revision, head_revision, upgrade_head
from jobhunter.db.models import Application, ApplicationState, Document, DocumentKind, Job

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TABLES = {
    "jobs", "job_embeddings", "applications", "documents", "runs", "llm_cache", "http_cache",
}  # fmt: skip


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = make_engine("sqlite://")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with make_sessionmaker(engine)() as s:
        yield s


def _job(**kw: object) -> Job:
    data = {
        "source": "manual",
        "external_id": "1",
        "url": "https://x",
        "title": "Dev",
        "company": "ACME",
    }
    data.update(kw)
    return Job(**data)


def test_all_tables_created(engine: Engine) -> None:
    assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES


def test_insert_job_with_application_and_document(session: Session) -> None:
    job = _job()
    job.application = Application()
    job.documents.append(Document(kind=DocumentKind.CV, snapshot={"a": 1}))
    session.add(job)
    session.commit()
    assert job.application.state is ApplicationState.NEW
    assert job.seniority == "unknown"
    assert job.is_active is True
    assert job.documents[0].version == 1


def test_source_external_id_unique(session: Session) -> None:
    session.add_all([_job(), _job()])
    with pytest.raises(IntegrityError):
        session.commit()


def test_invalid_enum_rejected(session: Session) -> None:
    session.add(_job(seniority="guru"))
    with pytest.raises(StatementError):
        session.commit()


def test_foreign_keys_enforced(session: Session) -> None:
    session.add(Application(job_id=999))
    with pytest.raises(IntegrityError):
        session.commit()


def test_migration_matches_models(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    assert current_revision(url) is None
    upgrade_head(url, ROOT)
    assert current_revision(url) == head_revision(ROOT)
    # Falla si los modelos tienen cambios no reflejados en una migración.
    command.check(alembic_config(url, ROOT))
    eng = make_engine(url)
    with eng.connect() as conn:
        tables = {r[0] for r in conn.execute(text("select name from sqlite_master"))}
    eng.dispose()
    assert tables >= EXPECTED_TABLES
