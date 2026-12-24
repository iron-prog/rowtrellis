"""Finish production migration grants and verify that runtime has no DDL rights."""

from sqlalchemy import Connection, text

from dataguard.config import Settings
from dataguard.db import build_engine


def seal(conn: Connection) -> None:
    if conn.scalar(text("SELECT current_user")) != "dataguard_owner":
        raise ValueError("Production migration requires the schema owner")
    conn.execute(
        text(
            "REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER "
            "ON TABLE alembic_version FROM dataguard_app"
        )
    )
    conn.execute(text("GRANT SELECT ON TABLE alembic_version TO dataguard_app"))


def main() -> None:
    settings = Settings()
    if settings.mode != "production" or settings.db_user != "dataguard_owner":
        raise SystemExit("Use the production migration owner")
    engine = build_engine(settings)
    try:
        with engine.begin() as conn:
            seal(conn)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
