"""Engine setup and readiness probe without implicit schema creation."""

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from dataguard import SCHEMA_REVISION
from dataguard.config import Settings


def build_engine(settings: Settings) -> Engine:
    connect_args: dict[str, int | str] = {"connect_timeout": settings.db_connect_timeout}
    if settings.mode == "production" and settings.db_user == "dataguard_app":
        connect_args["options"] = (
            f"-c statement_timeout={settings.db_statement_timeout_seconds * 1000} "
            f"-c lock_timeout={settings.db_lock_timeout_seconds * 1000} "
            "-c idle_in_transaction_session_timeout="
            f"{settings.db_idle_transaction_timeout_seconds * 1000}"
        )
    return create_engine(
        settings.sqlalchemy_url(),
        pool_pre_ping=True,
        connect_args=connect_args,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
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
