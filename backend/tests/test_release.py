"""Release regressions for strict inputs, exports and maintenance cleanup."""

import csv
import hashlib
import io
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from dataguard.api import create_app
from dataguard.approval import export
from dataguard.comparison.engine import Record
from dataguard.ingestion.types import IngestionError
from dataguard.operations.storage import reconcile_originals
from dataguard.strict_json import loads_strict
from dataguard.validation.contract import Contract


@pytest.mark.parametrize(
    "raw",
    [
        b'{"a":1,"a":2}',
        b'{"outer":{"a":1,"\\u0061":2}}',
        b'{"value":NaN}',
        b'{"value":Infinity}',
        b'{"value":1e999}',
        b'{"value":"\xff"}',
    ],
)
def test_unambiguous_requests(raw):
    with pytest.raises(ValueError):
        loads_strict(raw)
    with TestClient(create_app()) as client:
        response = client.post(
            "/v1/auth/login", content=raw, headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 422
        assert response.json()["error"] == "invalid_request"
        assert response.headers["cache-control"] == "no-store"


def test_exact_export_and_csv_text_safety():
    import json

    contract = Contract.model_validate(
        {
            "schema_version": 1,
            "fields": [
                {"name": "sku", "kind": "string"},
                {"name": "stock", "kind": "integer"},
                {"name": "price", "kind": "decimal"},
                {"name": "note", "kind": "string", "required": False},
            ],
            "primary_key": ["sku"],
        }
    )
    row = {
        "dataset_id": uuid4(),
        "version": 2,
        "contract_sha256": "a" * 64,
        "projected_sha256": "b" * 64,
    }
    data = {"sku": "=SUM(1,2)", "stock": 9007199254740993, "price": "0.123456789", "note": None}
    records = {"a": Record("a", 1, data)}
    ident = uuid4()
    with (
        patch.object(export, "verified_snapshot", return_value=(row, contract, records)),
        patch.object(export, "audit") as audit,
    ):
        kwargs = {"workspace_id": uuid4(), "actor": "test"}
        canonical = export.snapshot_export(None, ident, "json", **kwargs)
        parsed = json.loads(canonical.content)
        assert parsed["records"][0]["data"] == data
        assert (
            canonical.headers["X-DataGuard-Export-SHA256"]
            == hashlib.sha256(canonical.content).hexdigest()
        )
        sheet = export.snapshot_export(None, ident, "csv", **kwargs)
        assert list(csv.reader(io.StringIO(sheet.content.decode()))) == [
            ["sku", "stock", "price", "note"],
            ["'=SUM(1,2)", "9007199254740993", "0.123456789", ""],
        ]
        assert audit.call_count == 2
        with patch.object(export, "MAX_EXPORT_BYTES", 2), pytest.raises(IngestionError):
            export.snapshot_export(None, ident, "json", **kwargs)
        assert audit.call_count == 2


def put(root: Path, payload: bytes):
    digest = hashlib.sha256(payload).hexdigest()
    key = f"sha256/{digest[:2]}/{digest[2:]}"
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return key, (digest, len(payload)), path


def test_maintenance_reconciliation(tmp_path):
    key, metadata, reference = put(tmp_path, b"shared committed original")
    _, _, orphan = put(tmp_path, b"rolled back original")
    unknown = orphan.parent / "temporary"
    unknown.write_bytes(b"private")
    expected = {key: metadata}
    report = reconcile_originals(tmp_path, expected)
    assert report["orphans"] == 1 and report["deleted"] == 0 and report["skipped"] == 1
    assert orphan.exists()
    _, _, corrupt = put(tmp_path, b"another file")
    corrupt.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        reconcile_originals(tmp_path, expected, prune=True)
    assert reference.exists() and orphan.exists()
    corrupt.unlink()
    report = reconcile_originals(tmp_path, expected, prune=True)
    assert report["deleted"] == 1
    assert reference.exists() and unknown.exists() and not orphan.exists()
    reference.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        reconcile_originals(tmp_path, expected, prune=True)
