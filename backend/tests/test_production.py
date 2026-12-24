"""Configuration, privacy, monitoring and backup archive regressions."""

import hashlib
import io
import logging
import tarfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy.exc import OperationalError

from dataguard.api import create_app
from dataguard.config import Settings, read_secret
from dataguard.operations.metrics import RequestMetrics, operational_rows
from dataguard.operations.storage import (
    check_originals,
    export_originals,
    require_empty,
    restore_originals,
    storage_ready,
)


def settings(tmp_path, **overrides):
    password, token = tmp_path / "db-password", tmp_path / "metrics-token"
    password.write_text("a" * 64 + "\n")
    token.write_text("b" * 64 + "\n")
    values = dict(
        mode="production",
        db_user="dataguard_app",
        db_password_file=password,
        metrics_token_file=token,
        public_host="example.test",
        storage_dir=tmp_path,
    )
    return Settings(**(values | overrides))


@pytest.mark.parametrize(
    "overrides",
    [
        {"db_password_file": None},
        {"db_user": "postgres"},
        {"public_host": "*"},
        {"db_name": "other"},
        {"db_password": SecretStr("private-sentinel")},
        {"database_url": SecretStr("postgresql+psycopg://me:private-sentinel@localhost/dataguard")},
    ],
)
def test_production_rejects_unsafe_settings(tmp_path, overrides):
    with pytest.raises(ValidationError) as exc:
        settings(tmp_path, **overrides)
    assert "private-sentinel" not in str(exc.value)


def test_db_file_and_runtime_api_required(tmp_path):
    cfg = settings(tmp_path)
    assert cfg.sqlalchemy_url().password == "a" * 64
    with pytest.raises(ValueError, match="metrics token"):
        create_app(settings(tmp_path, metrics_token_file=None), engine=MagicMock())
    with pytest.raises(ValueError, match="restricted runtime role"):
        create_app(settings(tmp_path, db_user="dataguard_owner"), engine=MagicMock())


@pytest.mark.parametrize("content", [b"", b"x" * 64, b"a" * 66, b"a" * 64 + b"extra", b"\xff"])
def test_secret_file_invalid_values_are_rejected(tmp_path, content):
    path = tmp_path / "bad"
    path.write_bytes(content)
    with pytest.raises(ValueError):
        read_secret(path)
    with pytest.raises(ValueError, match="mounted secret"):
        read_secret(tmp_path / "absent")


def test_production_http_privacy_and_metrics(tmp_path, monkeypatch, caplog):
    cfg = settings(tmp_path)
    monkeypatch.setattr("dataguard.api.operational_rows", lambda *_: ["dataguard_database_ready 1"])
    with (
        TestClient(create_app(cfg, engine=MagicMock()), base_url="http://example.test") as client,
        caplog.at_level(logging.INFO, logger="dataguard.http"),
    ):
        result = client.get("/private-path?secret=do-not-log", headers={"X-Request-ID": "fake"})
        assert result.status_code == 404
        assert len(result.headers["X-Request-ID"]) == 32
        assert result.headers["X-Request-ID"] != "fake"
        assert client.get("/health/live").status_code == 200
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/health/live", headers={"Host": "wrong.test"}).status_code == 400
        assert client.get("/metrics").status_code == 401
        assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
        auth = {"Authorization": "Bearer " + "b" * 64, "Host": "api"}
        metrics = client.get("/metrics", headers=auth)
        assert metrics.status_code == 200
        assert "dataguard_database_ready 1" in metrics.text
        assert 'method="GET",status_class="2xx"' in metrics.text
        assert "dataguard_http_request_duration_seconds_bucket" in metrics.text
        assert "no-store" in metrics.headers["cache-control"]
    assert "private-path" not in caplog.text and "do-not-log" not in caplog.text
    assert "fake" not in caplog.text and "b" * 64 not in caplog.text
    assert '"route":"/health/live"' in caplog.text


def test_dev_docs_enabled_metrics_disabled():
    with TestClient(create_app(Settings(), engine=MagicMock())) as client:
        assert client.get("/docs").status_code == 200
        assert client.get("/metrics").status_code == 404


def test_production_readiness_requires_writable_volume(tmp_path, monkeypatch):
    missing = tmp_path / "missing"
    monkeypatch.setattr("dataguard.api.database_ready", lambda _: True)
    with TestClient(
        create_app(settings(tmp_path, storage_dir=missing), engine=MagicMock()),
        base_url="http://example.test",
    ) as client:
        assert client.get("/health/ready").status_code == 503
        missing.mkdir()
        assert client.get("/health/ready").status_code == 200


def test_metrics_dependency_outage_does_not_leak(tmp_path):
    engine = MagicMock()
    engine.connect.side_effect = OperationalError("private-sentinel", {}, Exception("hidden"))
    rows = "\n".join(operational_rows(engine, tmp_path / "absent"))
    assert "dataguard_database_ready 0" in rows
    assert "dataguard_storage_ready 0" in rows
    assert "private-sentinel" not in rows


def test_histogram_bounded_labels_and_counts():
    metrics = RequestMetrics()
    metrics.start()
    assert "dataguard_http_in_flight 1" in metrics.render()
    metrics.finish("CUSTOM_PRIVATE_METHOD", 503, 0.03)
    rows = "\n".join(metrics.render())
    assert 'method="OTHER",status_class="5xx"' in rows
    assert 'bucket{le="+Inf"} 1' in rows
    assert 'bucket{le="0.01"} 0' in rows
    assert "CUSTOM_PRIVATE_METHOD" not in rows


def original(tmp_path):
    data = b"SKU,stock\nA,3\n"
    digest = hashlib.sha256(data).hexdigest()
    key = f"sha256/{digest[:2]}/{digest[2:]}"
    root = tmp_path / "source"
    target = root / key
    target.parent.mkdir(parents=True)
    target.write_bytes(data)
    return root, {key: (digest, len(data))}, data


def test_backup_archive_roundtrip_and_orphan_exclusion(tmp_path):
    root, expected, data = original(tmp_path)
    (root / "unreferenced").write_bytes(b"orphan")
    stream = io.BytesIO()
    export_originals(root, expected, stream)
    restored = tmp_path / "restore"
    restored.mkdir()
    stream.seek(0)
    restore_originals(restored, expected, stream)
    check_originals(restored, expected)
    assert (restored / next(iter(expected))).read_bytes() == data
    assert not (restored / "unreferenced").exists()
    with pytest.raises(ValueError, match="fresh"):
        require_empty(restored)


@pytest.mark.parametrize(
    "variant", ["traversal", "symlink", "duplicate", "digest", "missing", "size"]
)
def test_archive_rejects_unsafe_or_incomplete_members(tmp_path, variant):
    _, expected, data = original(tmp_path)
    key = next(iter(expected))
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        if variant != "missing":
            info = tarfile.TarInfo("../outside" if variant == "traversal" else key)
            content = b"x" * len(data) if variant == "digest" else data
            if variant == "size":
                content += b"x"
            info.size = len(content)
            if variant == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "../../outside"
            archive.addfile(info, io.BytesIO(content))
            if variant == "duplicate":
                archive.addfile(info, io.BytesIO(content))
    stream.seek(0)
    target = tmp_path / "restore"
    target.mkdir()
    with pytest.raises(ValueError):
        restore_originals(target, expected, stream)
    assert list(target.iterdir()) == []
    assert not (tmp_path / "outside").exists()


def test_missing_and_symlinked_originals_fail_backup(tmp_path):
    root, expected, _ = original(tmp_path)
    original_file = root / next(iter(expected))
    original_file.unlink()
    with pytest.raises(ValueError, match="unsafe"):
        check_originals(root, expected)
    original_file.symlink_to(Path(__file__))
    with pytest.raises(ValueError, match="unsafe"):
        export_originals(root, expected, io.BytesIO())
    assert storage_ready(root)
    assert not storage_ready(tmp_path / "nonexistent")
