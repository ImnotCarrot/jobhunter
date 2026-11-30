"""Helpers de Alembic usados por la CLI, doctor y los tests."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from jobhunter.db.session import make_engine


def alembic_config(db_url: str, root: Path | None = None) -> Config:
    if root is None:
        from jobhunter.config import get_paths

        root = get_paths().root
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    cfg.attributes["db_url"] = db_url
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_head(db_url: str, root: Path | None = None) -> None:
    command.upgrade(alembic_config(db_url, root), "head")


def head_revision(root: Path | None = None) -> str | None:
    cfg = alembic_config("sqlite://", root)
    return ScriptDirectory.from_config(cfg).get_current_head()


def current_revision(db_url: str) -> str | None:
    engine = make_engine(db_url)
    try:
        with engine.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()
    finally:
        engine.dispose()
