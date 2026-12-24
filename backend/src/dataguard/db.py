"""Engine setup and readiness probe without implicit schema creation."""

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from dataguard import SCHEMA_REVISION
from dataguard.config import Settings


def build_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.sqlalchemy_url(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": settings.db_connect_timeout},
        pool_size=5,
        max_overflow=2,
        pool_timeout=3,
        hide_parameters=True,
    )


def database_ready(engine: Engine) -> bool:
    try:
        with engine.connect() as conn:
            # A database that responds but lacks the expected migration is not ready.
            conn.execute(text("SET LOCAL statement_timeout = '2s'"))
            versions = conn.execute(text("SELECT version_num FROM alembic_version")).scalars()
            return list(versions) == [SCHEMA_REVISION]
    except SQLAlchemyError:
        return False
