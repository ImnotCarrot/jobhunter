from logging.config import fileConfig

from alembic import context

import jobhunter.db.models  # noqa: F401  (registra las tablas en Base.metadata)
from jobhunter.db.base import Base
from jobhunter.db.session import make_engine

config = context.config

# configure_logger=False permite a los tests/doctor invocar Alembic sin pisar el logging.
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _db_url() -> str:
    # Prioridad: URL inyectada (tests/doctor) > config de la app.
    url = config.attributes.get("db_url") or config.get_main_option("sqlalchemy.url")
    if url:
        return url
    from jobhunter.config import get_paths

    return get_paths().db_url


def run_migrations_offline() -> None:
    context.configure(
        url=_db_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(_db_url())
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
