from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy.exc import OperationalError

from dataguard import SCHEMA_REVISION, __version__
from dataguard.api import create_app
from dataguard.config import Settings
from dataguard.db import build_engine, database_ready
from dataguard.models import Base


def test_version():
    assert __version__ == "0.10.1"
    assert SCHEMA_REVISION == "20261224_0008"


def test_public_openapi_uses_product_name_without_changing_api_version():
    with TestClient(create_app(Settings(), engine=MagicMock())) as client:
        info = client.get("/openapi.json").json()["info"]
        assert info["title"] == "RowTrellis"
        assert info["version"] == "0.10.1"


def test_url_safe_password():
    settings = Settings(db_password=SecretStr("x@y:/?%"), db_name="test")
    url = settings.sqlalchemy_url()
    assert url.password == "x@y:/?%"  # noqa: S105 - synthetic test value
    assert "x@y:/?%" not in repr(settings)
    assert "x@y:/?%" not in str(url)


def test_url_override(monkeypatch):
    monkeypatch.setenv("DATAGUARD_DATABASE_URL", "postgresql+psycopg://u:p@db:1234/example")
    settings = Settings()
    assert settings.sqlalchemy_url().host == "db"
    assert settings.sqlalchemy_url().database == "example"
    assert settings.sqlalchemy_url().port == 1234


@pytest.mark.parametrize("url", ["sqlite:///example", "invalid", "postgresql+psycopg://host"])
def test_invalid_database_url(url):
    with pytest.raises(ValidationError):
        Settings(database_url=SecretStr(url))


@pytest.mark.parametrize("port", [0, 65536])
def test_invalid_port(port):
    with pytest.raises(ValidationError):
        Settings(db_port=port)


def test_engine_is_lazy():
    engine = build_engine(Settings())
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.hide_parameters
    finally:
        engine.dispose()


def test_liveness_does_not_query_database():
    engine = MagicMock()
    with TestClient(create_app(Settings(), engine=engine)) as client:
        assert client.get("/health/live").json() == {"status": "ok", "version": __version__}
        engine.connect.assert_not_called()
    engine.dispose.assert_not_called()


@pytest.mark.parametrize(
    ("versions", "expected"),
    [([SCHEMA_REVISION], True), ([], False), (["old"], False), ([SCHEMA_REVISION, "other"], False)],
)
def test_ready_requires_exact_revision(versions, expected):
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    conn.execute.return_value.scalars.return_value = versions
    assert database_ready(engine) is expected


def test_database_error_is_sanitized():
    engine = MagicMock()
    engine.connect.side_effect = OperationalError("select", {}, Exception("sensitive details"))
    with TestClient(create_app(Settings(), engine=engine)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "version": __version__}
    assert "sensitive details" not in response.text


def test_ready_success():
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.scalars.return_value = [
        SCHEMA_REVISION
    ]
    with TestClient(create_app(Settings(), engine=engine)) as client:
        assert client.get("/health/ready").status_code == 200


def test_owned_engine_disposed():
    with patch("dataguard.api.build_engine") as build:
        with TestClient(create_app(Settings())):
            pass
        build.return_value.dispose.assert_called_once()


def test_no_data_endpoints():
    with TestClient(create_app(Settings(), engine=MagicMock())) as client:
        assert client.post("/submissions", json={}).status_code == 404


def test_all_models_loaded():
    assert set(Base.metadata.tables) == {
        "workspaces",
        "suppliers",
        "datasets",
        "contract_versions",
        "submissions",
        "validation_runs",
        "issues",
        "approvals",
        "snapshots",
        "snapshot_records",
        "dataset_heads",
        "audit_events",
        "ingestion_batches",
        "normalized_records",
        "validation_summaries",
        "comparison_runs",
        "comparison_records",
        "comparison_changes",
        "accounts",
        "workspace_members",
        "workspace_invitations",
        "auth_sessions",
        "processing_jobs",
        "job_schedules",
        "processing_nodes",
    }
