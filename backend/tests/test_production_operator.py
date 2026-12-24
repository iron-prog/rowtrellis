"""Host-side operator guardrails without a Docker daemon."""

import importlib.util
import json
import stat
from pathlib import Path
from unittest.mock import MagicMock

import pytest

SPEC = importlib.util.spec_from_file_location(
    "production_ops", Path(__file__).resolve().parents[2] / "scripts" / "production.py"
)
assert SPEC is not None and SPEC.loader is not None
ops = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ops)


def test_secrets_private_unique_and_no_overwrite(tmp_path):
    target = tmp_path / "secret"
    ops.generate_secrets(target, "localhost", False)
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    values = [ops.secret_file(target / name) for name in ops.SECRET_NAMES]
    assert len(set(values)) == len(ops.SECRET_NAMES)
    assert all(stat.S_IMODE((target / name).stat().st_mode) == 0o444 for name in ops.SECRET_NAMES)
    with pytest.raises(ValueError, match="not empty"):
        ops.generate_secrets(target, "localhost", False)
    with pytest.raises(ValueError):
        ops.generate_secrets(tmp_path / "bad", "*", False)


def test_backup_bundle_roundtrip_and_tampering(tmp_path):
    compose = MagicMock()
    compose.sql.return_value = ops.SCHEMA
    compose.db.side_effect = lambda *_, stdout: stdout.write(b"test database dump")
    compose.storage.side_effect = lambda *_, stdout: stdout.write(b"original archive")
    bundle = tmp_path / "backup"
    ops.create_backup(compose, bundle)
    assert ops.verify_bundle(bundle)["schema"] == ops.SCHEMA
    assert stat.S_IMODE(bundle.stat().st_mode) == 0o700
    assert (bundle / "manifest.json").stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError, match="exists"):
        ops.create_backup(compose, bundle)
    (bundle / "database.dump").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksum"):
        ops.verify_bundle(bundle)


def test_failed_backup_never_publishes_bundle(tmp_path):
    compose = MagicMock()
    compose.sql.return_value = ops.SCHEMA
    compose.db.side_effect = OSError("private error")
    with pytest.raises(OSError):
        ops.create_backup(compose, tmp_path / "backup")
    assert not list(tmp_path.iterdir())


def test_restore_refuses_existing_db_before_writes(tmp_path):
    bundle = tmp_path / "backup"
    bundle.mkdir()
    for name in ops.BUNDLE_FILES:
        (bundle / name).write_bytes(b"test fixture")
    manifest = {
        "format": ops.FORMAT,
        "schema": ops.SCHEMA,
        "files": {name: ops.fingerprint(bundle / name) for name in ops.BUNDLE_FILES},
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    compose = MagicMock()
    compose.sql.return_value = "1"
    with pytest.raises(ValueError, match="not fresh"):
        ops.restore_backup(compose, bundle)
    compose.db.assert_not_called()
    compose.storage.assert_not_called()


def test_maintenance_rejects_development_project_and_active_services(tmp_path):
    env = tmp_path / ".env"
    env.touch()
    with pytest.raises(ValueError, match="distinct"):
        ops.Compose(env, "dataguard")
    compose = ops.Compose(env, "isolated-qa")
    compose.run = MagicMock(return_value=MagicMock(stdout="db\nworker\n"))
    with pytest.raises(ValueError, match="Stop web"):
        compose.require_maintenance()
    compose.run.return_value.stdout = "db\n"
    compose.sql = MagicMock(return_value="1")
    with pytest.raises(ValueError, match="connections"):
        compose.require_maintenance()
    compose.sql.return_value = "0"
    compose.require_maintenance()
