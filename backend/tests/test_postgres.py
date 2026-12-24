"""Real PostgreSQL integration tests. The test DB must be dedicated and empty."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

import openpyxl
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, insert, inspect, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from dataguard import SCHEMA_REVISION
from dataguard.api import create_app
from dataguard.config import Settings
from dataguard.db import build_engine
from dataguard.ingestion.service import ingest, init_dataset, report
from dataguard.ingestion.types import ColumnMapping, IngestionError, MappingSpec
from dataguard.models import (
    Approval,
    AuditEvent,
    Base,
    ContractVersion,
    Dataset,
    DatasetHead,
    IngestionBatch,
    Issue,
    NormalizedRecord,
    Snapshot,
    SnapshotRecord,
    Submission,
    Supplier,
    ValidationRun,
    ValidationSummary,
    Workspace,
)
from dataguard.validation.contract import Contract
from dataguard.validation.service import publish_contract, validate_submission, validation_report

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def pg():
    raw = os.getenv("DATAGUARD_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("Set DATAGUARD_TEST_DATABASE_URL to a disposable dataguard_test database")
    url = make_url(raw)
    if url.database != "dataguard_test":
        pytest.fail("Integration tests require an explicitly named dataguard_test database")
    settings = Settings(database_url=SecretStr(raw))
    engine = build_engine(settings)
    existing = set(inspect(engine).get_table_names()) - {"alembic_version"}
    if existing:
        engine.dispose()
        pytest.fail("Test database is not empty; create a fresh disposable database")
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DATAGUARD_DATABASE_URL", raw)
        command.upgrade(cfg, "head")
        try:
            yield engine, cfg, settings
        finally:
            engine.dispose()
            command.downgrade(cfg, "base")


@pytest.fixture
def conn(pg):
    with pg[0].connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()


def add(conn, model, **values):
    ident = uuid4()
    conn.execute(insert(model).values(id=ident, **values))
    return ident


def dataset(conn, name):
    workspace = add(conn, Workspace, name=name, slug=name)
    supplier = add(conn, Supplier, workspace_id=workspace, name="supplier")
    dataset_id = add(conn, Dataset, supplier_id=supplier, name="stock", slug="stock")
    contract = add(conn, ContractVersion, dataset_id=dataset_id, version=1, rules={"sku": {}})
    submission = add(
        conn,
        Submission,
        dataset_id=dataset_id,
        original_name="inventory.csv",
        storage_key="sha256/test",
        sha256="a" * 64,
        byte_size=500,
        feed_mode="full",
    )
    return workspace, dataset_id, contract, submission


def run(conn, data, *, outcome="pass", **extra):
    _, dataset_id, contract, submission = data
    return add(
        conn,
        ValidationRun,
        dataset_id=dataset_id,
        contract_version_id=contract,
        submission_id=submission,
        status="succeeded",
        row_count=2,
        outcome=outcome,
        finished_at=datetime.now(UTC),
        **extra,
    )


def accept(conn, data, run_id, outcome="pass"):
    add(
        conn,
        Approval,
        validation_run_id=run_id,
        run_outcome=outcome,
        decision="approved",
        actor="test-reviewer",
    )
    return add(conn, Snapshot, dataset_id=data[1], validation_run_id=run_id)


def rejected(conn, operation):
    with pytest.raises(IntegrityError), conn.begin_nested():
        operation()


def test_migration_schema_and_metadata(pg):
    engine, cfg, _ = pg
    assert set(inspect(engine).get_table_names()) == set(Base.metadata.tables) | {"alembic_version"}
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == SCHEMA_REVISION
    command.check(cfg)


def test_migration_round_trip_and_ready(pg):
    engine, cfg, settings = pg
    with TestClient(create_app(settings, engine=engine)) as client:
        assert client.get("/health/ready").status_code == 200
        command.downgrade(cfg, "base")
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 503
        assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
        command.upgrade(cfg, "head")
        assert client.get("/health/ready").status_code == 200
        command.upgrade(cfg, "head")  # idempotent at head
        command.check(cfg)


def test_readiness_handles_locked_schema(pg):
    engine, _, settings = pg
    with engine.begin() as locked:
        locked.execute(text("LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE"))
        with TestClient(create_app(settings, engine=engine)) as client:
            assert client.get("/health/live").status_code == 200
            assert client.get("/health/ready").status_code == 503
    with TestClient(create_app(settings, engine=engine)) as client:
        assert client.get("/health/ready").status_code == 200


def test_full_lineage(conn):
    data = dataset(conn, "first")
    run_id = run(conn, data, outcome="review")
    issue = add(
        conn,
        Issue,
        validation_run_id=run_id,
        severity="warning",
        code="PRICE_CHANGE",
        row_number=2,
        field="price",
        message="Review",
        details={},
    )
    snap = accept(conn, data, run_id, "review")
    conn.execute(
        insert(SnapshotRecord).values(
            snapshot_id=snap,
            record_key="0007",
            source_row=2,
            data={"sku": "0007", "price": "19.95"},
        )
    )
    conn.execute(insert(DatasetHead).values(dataset_id=data[1], snapshot_id=snap))
    next_run = run(conn, data, baseline_snapshot_id=snap)
    add(
        conn,
        AuditEvent,
        workspace_id=data[0],
        actor="test-reviewer",
        action="accept",
        entity_type="snapshot",
        entity_id=snap,
    )
    assert conn.scalar(select(SnapshotRecord.record_key)) == "0007"
    assert (
        conn.scalar(select(DatasetHead.snapshot_id).where(DatasetHead.dataset_id == data[1]))
        == snap
    )
    assert (
        conn.scalar(select(ValidationRun.baseline_snapshot_id).where(ValidationRun.id == next_run))
        == snap
    )
    assert conn.scalar(select(Issue.code).where(Issue.id == issue)) == "PRICE_CHANGE"


@pytest.mark.parametrize("field", ["submission_id", "contract_version_id", "baseline_snapshot_id"])
def test_cross_dataset_validation_rejected(conn, field):
    left, right = dataset(conn, "left"), dataset(conn, "right")
    right_run = run(conn, right)
    right_snap = accept(conn, right, right_run)
    values = {"dataset_id": left[1], "submission_id": left[3], "contract_version_id": left[2]}
    values[field] = {
        "submission_id": right[3],
        "contract_version_id": right[2],
        "baseline_snapshot_id": right_snap,
    }[field]
    rejected(conn, lambda: add(conn, ValidationRun, **values))


def test_cross_dataset_snapshot_and_head_rejected(conn):
    left, right = dataset(conn, "left"), dataset(conn, "right")
    right_run = run(conn, right)
    right_snap = accept(conn, right, right_run)
    rejected(conn, lambda: add(conn, Snapshot, dataset_id=left[1], validation_run_id=right_run))
    rejected(
        conn,
        lambda: conn.execute(
            insert(DatasetHead).values(dataset_id=left[1], snapshot_id=right_snap)
        ),
    )


def test_snapshot_requires_approval(conn):
    data = dataset(conn, "noapproval")
    run_id = run(conn, data)
    rejected(conn, lambda: add(conn, Snapshot, dataset_id=data[1], validation_run_id=run_id))
    add(
        conn,
        Approval,
        validation_run_id=run_id,
        run_outcome="pass",
        decision="rejected",
        actor="test",
    )
    rejected(conn, lambda: add(conn, Snapshot, dataset_id=data[1], validation_run_id=run_id))


def test_blocked_run_cannot_be_approved(conn):
    data = dataset(conn, "blocked")
    run_id = run(conn, data, outcome="block")
    rejected(
        conn,
        lambda: add(
            conn,
            Approval,
            validation_run_id=run_id,
            run_outcome="block",
            decision="approved",
            actor="test",
        ),
    )
    # A caller cannot misrepresent the actual outcome.
    rejected(
        conn,
        lambda: add(
            conn,
            Approval,
            validation_run_id=run_id,
            run_outcome="pass",
            decision="approved",
            actor="test",
        ),
    )


def test_queued_run_cannot_be_approved(conn):
    data = dataset(conn, "queued")
    run_id = add(
        conn, ValidationRun, dataset_id=data[1], contract_version_id=data[2], submission_id=data[3]
    )
    rejected(
        conn,
        lambda: add(
            conn,
            Approval,
            validation_run_id=run_id,
            run_outcome="pass",
            decision="approved",
            actor="test",
        ),
    )


def test_duplicate_contract_version(conn):
    data = dataset(conn, "duplicate")
    rejected(conn, lambda: add(conn, ContractVersion, dataset_id=data[1], version=1, rules={}))


@pytest.mark.parametrize("version,rules", [(0, {}), (2, ["invalid"])])
def test_invalid_contract(conn, version, rules):
    data = dataset(conn, "rules")
    rejected(
        conn, lambda: add(conn, ContractVersion, dataset_id=data[1], version=version, rules=rules)
    )


@pytest.mark.parametrize(
    "change", [{"sha256": "x" * 64}, {"byte_size": 0}, {"feed_mode": "bad"}, {"status": "unknown"}]
)
def test_bad_submission_metadata(conn, change):
    data = dataset(conn, "submission")
    values = dict(
        dataset_id=data[1],
        original_name="a.csv",
        storage_key="x",
        sha256="0" * 64,
        byte_size=1,
        feed_mode="full",
    )
    values.update(change)
    rejected(conn, lambda: add(conn, Submission, **values))


def test_succeeded_run_requires_result(conn):
    data = dataset(conn, "result")
    rejected(
        conn,
        lambda: add(
            conn,
            ValidationRun,
            dataset_id=data[1],
            submission_id=data[3],
            contract_version_id=data[2],
            status="succeeded",
        ),
    )


def test_issue_must_have_valid_severity_and_row(conn):
    data = dataset(conn, "issue")
    run_id = run(conn, data)
    for severity, row in [("unknown", 1), ("error", 0)]:
        rejected(
            conn,
            lambda severity=severity, row=row: add(
                conn,
                Issue,
                validation_run_id=run_id,
                severity=severity,
                code="CODE",
                row_number=row,
                message="test",
            ),
        )


def test_snapshot_record_key_unique(conn):
    data = dataset(conn, "record")
    snap = accept(conn, data, run(conn, data))
    stmt = insert(SnapshotRecord).values(
        snapshot_id=snap, record_key="0001", source_row=1, data={"sku": "0001"}
    )
    conn.execute(stmt)
    rejected(conn, lambda: conn.execute(stmt))


def test_approval_preserves_referenced_result(conn):
    data = dataset(conn, "immutable")
    run_id = run(conn, data)
    accept(conn, data, run_id)
    rejected(
        conn,
        lambda: conn.execute(
            update(ValidationRun).where(ValidationRun.id == run_id).values(outcome="review")
        ),
    )


def test_phase2_upgrade_preserves_phase1_data(pg):
    engine, cfg, _ = pg
    command.downgrade(cfg, "20261224_0001")
    assert "normalized_records" not in inspect(engine).get_table_names()
    with engine.begin() as conn:
        legacy = dataset(conn, "legacy")
    try:
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert conn.scalar(select(Dataset.id).where(Dataset.id == legacy[1])) == legacy[1]
            assert conn.scalar(select(Submission.id).where(Submission.id == legacy[3])) == legacy[3]
        command.check(cfg)
    finally:
        # Reset only our explicitly disposable test DB, not a customer DB.
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")


def supplier_args():
    return dict(
        workspace_slug="demo",
        workspace_name="Demo",
        supplier_name="Supplier",
        dataset_slug="inventory",
        dataset_name="Inventory",
    )


def mapping():
    return MappingSpec(
        columns=[
            ColumnMapping(source="SKU", target="sku", kind="string"),
            ColumnMapping(source="Price", target="price", kind="decimal"),
            ColumnMapping(source="Stock", target="stock", kind="integer"),
        ]
    )


def test_init_dataset_idempotent_and_no_rename(conn):
    ident = init_dataset(conn, **supplier_args())
    assert init_dataset(conn, **supplier_args()) == ident
    with pytest.raises(IngestionError, match="different name"):
        init_dataset(conn, **(supplier_args() | {"dataset_name": "Other"}))
    with pytest.raises(IngestionError, match="different name"):
        init_dataset(conn, **(supplier_args() | {"workspace_name": "Other"}))
    with pytest.raises(IngestionError, match="invalid"):
        init_dataset(conn, **(supplier_args() | {"dataset_slug": " "}))
    assert conn.scalar(select(Dataset.name).where(Dataset.id == ident)) == "Inventory"


def test_ingestion_and_report(conn, tmp_path):
    ident = init_dataset(conn, **supplier_args())
    path = tmp_path / "inventory.csv"
    path.write_bytes(b"SKU,Price,Stock,Note\n0001,19.950,5,extra\n0002,invalid,broken,x\n\n")
    storage = tmp_path / "storage"
    submission = ingest(
        conn, dataset_id=ident, path=path, mapping=mapping(), feed_mode="full", storage_root=storage
    )
    summary = report(conn, submission)
    assert summary["rows"] == 2 and summary["blank_rows"] == 1
    assert summary["invalid_rows"] == 1 and summary["issue_count"] == 2
    assert summary["unmapped_headers"] == ["Note"]
    assert summary["findings"] == [
        {
            "source_row": 3,
            "fields": [
                {"field": "price", "code": "invalid_decimal"},
                {"field": "stock", "code": "invalid_integer"},
            ],
        }
    ]
    assert "normalized_rows" not in summary
    assert "broken" not in str(summary)
    full = report(conn, submission, include_values=True)
    assert full["normalized_rows"][0]["data"] == {"sku": "0001", "price": "19.950", "stock": 5}
    assert full["normalized_rows"][1]["data"] == {"sku": "0002", "price": None, "stock": None}
    key = conn.scalar(select(Submission.storage_key).where(Submission.id == submission))
    assert (storage / key).read_bytes() == path.read_bytes()
    assert conn.scalar(select(Submission.status).where(Submission.id == submission)) == "received"
    assert conn.execute(select(Snapshot.id)).first() is None
    assert (
        conn.scalar(select(AuditEvent.action).where(AuditEvent.entity_id == submission))
        == "normalized"
    )
    repeat = ingest(
        conn,
        dataset_id=ident,
        path=path,
        mapping=mapping(),
        feed_mode="delta",
        storage_root=storage,
    )
    assert repeat != submission
    assert conn.scalar(select(Submission.storage_key).where(Submission.id == repeat)) == key
    assert report(conn, repeat)["feed_mode"] == "delta"


def test_ingestion_fails_without_partial_records(conn, tmp_path):
    path = tmp_path / "missing.csv"
    ident = init_dataset(conn, **supplier_args())
    with pytest.raises(IngestionError, match="Dataset does not exist"):
        ingest(
            conn,
            dataset_id=uuid4(),
            path=path,
            mapping=mapping(),
            feed_mode="full",
            storage_root=tmp_path,
        )
    with pytest.raises(IngestionError, match="Feed mode"):
        ingest(
            conn,
            dataset_id=ident,
            path=path,
            mapping=mapping(),
            feed_mode="invalid",
            storage_root=tmp_path,
        )
    path.write_bytes(b"SKU\n0001")
    with pytest.raises(IngestionError, match="mapped headers"):
        ingest(
            conn,
            dataset_id=ident,
            path=path,
            mapping=mapping(),
            feed_mode="full",
            storage_root=tmp_path / "storage",
        )
    assert not (tmp_path / "storage").exists()
    assert conn.execute(select(Submission.id)).first() is None
    with pytest.raises(IngestionError, match="does not exist"):
        report(conn, uuid4())


def test_staging_constraints(conn):
    _, _, _, submission = dataset(conn, "staging")
    rejected(
        conn,
        lambda: conn.execute(
            insert(NormalizedRecord).values(
                submission_id=submission, source_row=2, data={}, findings=[]
            )
        ),
    )
    batch = dict(
        submission_id=submission,
        file_format="csv",
        headers=["SKU"],
        mapping={},
        row_count=1,
        blank_rows=0,
        invalid_rows=0,
        issue_count=0,
    )
    rejected(
        conn, lambda: conn.execute(insert(IngestionBatch).values(**(batch | {"invalid_rows": 2})))
    )
    rejected(
        conn, lambda: conn.execute(insert(IngestionBatch).values(**(batch | {"sheet": "bad"})))
    )
    conn.execute(insert(IngestionBatch).values(**batch))
    rejected(
        conn,
        lambda: conn.execute(
            insert(NormalizedRecord).values(
                submission_id=submission, source_row=1, data={}, findings=[]
            )
        ),
    )
    row = insert(NormalizedRecord).values(
        submission_id=submission, source_row=2, data={"sku": "001"}, findings=[]
    )
    conn.execute(row)
    rejected(conn, lambda: conn.execute(row))


def test_xlsx_staging_and_transaction_rollback(conn, tmp_path):
    ident = init_dataset(conn, **supplier_args())
    path = tmp_path / "inventory.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Inventory"
    sheet.append(["SKU", "Price", "Stock"])
    sheet.append(["0007", 12.5, 3])
    sheet.append(["0008", "=1+1", 2])
    workbook.save(path)
    workbook.close()
    storage = tmp_path / "storage"
    # An interrupted caller must not leave partial DB state.
    with pytest.raises(RuntimeError, match="abort"), conn.begin_nested():
        ingest(
            conn,
            dataset_id=ident,
            path=path,
            mapping=mapping(),
            feed_mode="full",
            storage_root=storage,
        )
        raise RuntimeError("abort")
    assert conn.execute(select(Submission.id)).first() is None
    assert conn.execute(select(IngestionBatch.submission_id)).first() is None
    assert conn.execute(select(NormalizedRecord.submission_id)).first() is None
    assert conn.execute(select(AuditEvent.id)).first() is None
    assert len([p for p in storage.rglob("*") if p.is_file()]) == 1
    # The same original can safely be retried.
    submission = ingest(
        conn,
        dataset_id=ident,
        path=path,
        mapping=mapping(),
        feed_mode="full",
        storage_root=storage,
    )
    result = report(conn, submission, include_values=True)
    assert result["sheet"] == "Inventory"
    assert result["format"] == "xlsx"
    assert result["normalized_rows"][0]["data"] == {"sku": "0007", "price": "12.5", "stock": 3}
    assert result["findings"] == [
        {"source_row": 3, "fields": [{"field": "price", "code": "formula_not_supported"}]}
    ]


def business_contract(*, severity="error", minimum=0):
    return Contract.model_validate(
        {
            "schema_version": 1,
            "fields": [
                {"name": "sku", "kind": "string"},
                {"name": "price", "kind": "decimal"},
                {"name": "stock", "kind": "integer"},
            ],
            "primary_key": ["sku"],
            "rules": [
                {
                    "id": "nonnegative",
                    "kind": "range",
                    "field": "stock",
                    "minimum": minimum,
                    "severity": severity,
                },
                {"id": "price", "kind": "range", "field": "price", "minimum": "0"},
            ],
        }
    )


def staged_inventory(conn, tmp_path, *, rows=b"0001,12.50,3\n0002,14.50,-1\n"):
    ident = init_dataset(conn, **supplier_args())
    path = tmp_path / "inventory.csv"
    path.write_bytes(b"SKU,Price,Stock\n" + rows)
    submission = ingest(
        conn,
        dataset_id=ident,
        path=path,
        mapping=mapping(),
        feed_mode="full",
        storage_root=tmp_path / "storage",
    )
    return ident, submission


def test_contract_publication_versioning_immutability_and_audit(conn):
    ident = init_dataset(conn, **supplier_args())
    with pytest.raises(IngestionError, match="Dataset does not exist"):
        publish_contract(conn, uuid4(), business_contract())
    first = publish_contract(conn, ident, business_contract())
    repeat = publish_contract(conn, ident, business_contract())
    second = publish_contract(conn, ident, business_contract(severity="warning"))
    assert first["version"] == 1 and first["created"]
    assert repeat == first | {"created": False}
    assert second["version"] == 2 and second["created"]
    assert second["sha256"] != first["sha256"]
    assert (
        len(
            conn.execute(
                select(AuditEvent.id).where(AuditEvent.action == "contract_published")
            ).all()
        )
        == 2
    )
    rejected(
        conn,
        lambda: conn.execute(
            update(ContractVersion)
            .where(ContractVersion.id == UUID(first["contract_id"]))
            .values(rules={})
        ),
    )
    rejected(
        conn,
        lambda: conn.execute(
            delete(ContractVersion).where(ContractVersion.id == UUID(first["contract_id"]))
        ),
    )
    assert (
        conn.scalar(
            select(ContractVersion.version).where(ContractVersion.id == UUID(first["contract_id"]))
        )
        == 1
    )


def test_persisted_validation_history_outcomes_and_privacy(conn, tmp_path):
    ident, submission = staged_inventory(conn, tmp_path)
    error = publish_contract(conn, ident, business_contract())
    severity = {"error": "blocked", "warning": "review", "info": "ready"}
    previous_reports = []
    for level, state in severity.items():
        published = publish_contract(conn, ident, business_contract(severity=level))
        run_id = validate_submission(conn, submission, UUID(published["contract_id"]))
        report_ = validation_report(conn, run_id)
        expected_outcome = {"error": "block", "warning": "review", "info": "pass"}[level]
        assert report_["outcome"] == expected_outcome
        assert report_["counts"][level] == 1 and report_["issue_count"] == 1
        assert report_["rows"] == 2 and report_["stored_issue_count"] == 1
        assert report_["omitted_issue_count"] == 0
        assert report_["contract_sha256"] == published["sha256"]
        assert report_["findings"][0]["code"] == "out_of_range"
        assert report_["findings"][0]["source_row"] == 3
        assert "14.50" not in str(report_) and "0002" not in str(report_["findings"])
        assert conn.scalar(select(Submission.status).where(Submission.id == submission)) == state
        previous_reports.append((run_id, report_))
    assert previous_reports[0][1]["contract_id"] == error["contract_id"]
    for run_id, original in previous_reports:
        assert validation_report(conn, run_id) == original
    assert len(conn.execute(select(ValidationSummary.validation_run_id)).all()) == 3
    assert len(conn.execute(select(Issue.id)).all()) == 3
    assert (
        len(conn.execute(select(AuditEvent.id).where(AuditEvent.action == "validated")).all()) == 3
    )
    assert conn.execute(select(Approval.id)).first() is None
    assert conn.execute(select(Snapshot.id)).first() is None


def test_normalization_errors_are_blocking_and_not_duplicated(conn, tmp_path):
    ident, submission = staged_inventory(conn, tmp_path, rows=b"0001,PRIVATE_BAD_PRICE,3\n")
    published = publish_contract(conn, ident, business_contract())
    run_id = validate_submission(conn, submission, UUID(published["contract_id"]))
    report_ = validation_report(conn, run_id)
    assert report_["counts"]["error"] == 1
    assert report_["outcome"] == "block"
    assert report_["findings"][0]["conversion_code"] == "invalid_decimal"
    assert "PRIVATE_BAD_PRICE" not in str(report_)


def test_validation_scope_and_legacy_contract_guard(conn, tmp_path):
    ident, submission = staged_inventory(conn, tmp_path)
    old = dataset(conn, "legacy")
    with pytest.raises(IngestionError, match="Submission does not exist"):
        validate_submission(conn, uuid4(), old[2])
    with pytest.raises(IngestionError, match="Contract does not exist"):
        validate_submission(conn, submission, old[2])
    with pytest.raises(IngestionError, match="unsupported format"):
        validate_submission(conn, old[3], old[2])
    new = publish_contract(conn, old[1], business_contract())
    assert new["version"] == 2
    with pytest.raises(IngestionError, match="no normalized batch"):
        validate_submission(conn, old[3], UUID(new["contract_id"]))
    published = publish_contract(conn, ident, business_contract())
    conn.execute(update(Submission).where(Submission.id == submission).values(status="accepted"))
    with pytest.raises(IngestionError, match="cannot be validated"):
        validate_submission(conn, submission, UUID(published["contract_id"]))
    conn.execute(update(Submission).where(Submission.id == submission).values(status="received"))
    run_id = validate_submission(conn, submission, UUID(published["contract_id"]))
    add(
        conn,
        Approval,
        validation_run_id=run_id,
        run_outcome="block",
        decision="rejected",
        actor="test-reviewer",
    )
    with pytest.raises(IngestionError, match="approval decision"):
        validate_submission(conn, submission, UUID(published["contract_id"]))
    with pytest.raises(IngestionError, match="report does not exist"):
        validation_report(conn, uuid4())


@pytest.mark.parametrize(
    ("target", "values"),
    [
        ("batch", {"mapping": {}}),
        ("batch", {"row_count": 25001}),
        ("batch", {"row_count": 3}),
        ("batch", {"row_count": 1}),
        ("batch", {"issue_count": 1}),
        ("record", {"data": {"sku": "0001", "price": "12.5"}}),
        ("record", {"data": {"sku": "0001", "price": {"nested": True}, "stock": 3}}),
        ("record", {"data": {"sku": None, "price": "12.50", "stock": 3}}),
        ("record", {"findings": [{"field": "sku", "code": "invalid_decimal"}]}),
        ("record", {"findings": [{"field": "unknown", "code": "invalid_decimal"}]}),
        ("record", {"findings": [{"field": "sku", "code": "PRIVATE_VALUE"}]}),
        ("record", {"findings": ["bad"]}),
    ],
)
def test_corrupt_staging_fails_closed(conn, tmp_path, target, values):
    ident, submission = staged_inventory(conn, tmp_path)
    published = publish_contract(conn, ident, business_contract())
    if target == "batch":
        stmt = update(IngestionBatch).where(IngestionBatch.submission_id == submission)
    else:
        stmt = update(NormalizedRecord).where(
            NormalizedRecord.submission_id == submission, NormalizedRecord.source_row == 2
        )
    conn.execute(stmt.values(**values))
    with pytest.raises(IngestionError) as exc:
        validate_submission(conn, submission, UUID(published["contract_id"]))
    assert exc.value.code == "invalid_staging"
    assert conn.execute(select(ValidationRun.id)).first() is None
    assert conn.scalar(select(Submission.status).where(Submission.id == submission)) == "received"


def test_validation_atomic_rollback_and_retry(conn, tmp_path):
    ident, submission = staged_inventory(conn, tmp_path)
    published = publish_contract(conn, ident, business_contract())
    with (
        pytest.raises(RuntimeError, match="simulated failure"),
        conn.begin_nested(),
        patch("dataguard.validation.service.audit", side_effect=RuntimeError("simulated failure")),
    ):
        validate_submission(conn, submission, UUID(published["contract_id"]))
    assert conn.scalar(select(Submission.status).where(Submission.id == submission)) == "received"
    assert conn.execute(select(ValidationRun.id)).first() is None
    assert conn.execute(select(ValidationSummary.validation_run_id)).first() is None
    assert conn.execute(select(Issue.id)).first() is None
    run_id = validate_submission(conn, submission, UUID(published["contract_id"]))
    assert validation_report(conn, run_id)["outcome"] == "block"


def test_report_cap_persists_totals_and_detects_missing_issues(conn, tmp_path, monkeypatch):
    ident, submission = staged_inventory(conn, tmp_path, rows=b"0001,12.50,-1\n0002,14.50,-2\n")
    published = publish_contract(conn, ident, business_contract())
    monkeypatch.setattr("dataguard.validation.engine.MAX_STORED_ISSUES", 1)
    run_id = validate_submission(conn, submission, UUID(published["contract_id"]))
    result = validation_report(conn, run_id)
    assert result["issue_count"] == 2 and result["stored_issue_count"] == 1
    assert result["omitted_issue_count"] == 1
    rejected(
        conn,
        lambda: conn.execute(
            update(ValidationSummary)
            .where(ValidationSummary.validation_run_id == run_id)
            .values(stored_issue_count=3)
        ),
    )
    conn.execute(delete(Issue).where(Issue.validation_run_id == run_id))
    with pytest.raises(IngestionError, match="Stored finding count"):
        validation_report(conn, run_id)


def test_phase3_migration_preserves_phase2_data_and_legacy_runs(pg, tmp_path):
    engine, cfg, _ = pg
    command.downgrade(cfg, "20261224_0002")
    assert "validation_summaries" not in inspect(engine).get_table_names()
    with engine.begin() as conn:
        ident, submission = staged_inventory(conn, tmp_path)
        legacy = dataset(conn, "legacy2")
        run_id = run(conn, legacy)
    try:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            assert report(conn, submission)["rows"] == 2
            assert conn.scalar(select(ValidationRun.id).where(ValidationRun.id == run_id)) == run_id
            published = publish_contract(conn, ident, business_contract())
            result = validate_submission(conn, submission, UUID(published["contract_id"]))
            assert validation_report(conn, result)["outcome"] == "block"
        command.check(cfg)
    finally:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")


def test_concurrent_contract_publication_serializes_versions(pg):
    engine, cfg, _ = pg
    with engine.begin() as conn:
        ident = init_dataset(conn, **supplier_args())
    try:
        barrier = Barrier(2)

        def publish(severity):
            barrier.wait(timeout=10)
            with engine.begin() as conn:
                return publish_contract(conn, ident, business_contract(severity=severity))

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(publish, ["error", "warning"]))
        assert {r["version"] for r in results} == {1, 2}
        assert all(r["created"] for r in results)
        with engine.connect() as conn:
            assert len(conn.execute(select(ContractVersion.id)).all()) == 2
    finally:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")


def test_concurrent_validation_appends_independent_runs(pg, tmp_path):
    engine, cfg, _ = pg
    with engine.begin() as conn:
        ident, submission = staged_inventory(conn, tmp_path)
        published = publish_contract(conn, ident, business_contract())
    try:
        barrier = Barrier(2)

        def execute(_):
            barrier.wait(timeout=10)
            with engine.begin() as conn:
                return validate_submission(conn, submission, UUID(published["contract_id"]))

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(execute, range(2)))
        assert results[0] != results[1]
        with engine.connect() as conn:
            reports = [validation_report(conn, result) for result in results]
            assert reports[0] | {"validation_run_id": reports[1]["validation_run_id"]} == reports[1]
            assert reports[0]["outcome"] == "block"
            assert len(conn.execute(select(ValidationRun.id)).all()) == 2
            assert (
                conn.scalar(select(Submission.status).where(Submission.id == submission))
                == "blocked"
            )
    finally:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
