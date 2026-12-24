"""Real PostgreSQL integration tests. The test DB must be dedicated and empty."""

import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import insert, inspect, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from dataguard import SCHEMA_REVISION
from dataguard.api import create_app
from dataguard.config import Settings
from dataguard.db import build_engine
from dataguard.models import (
    Approval,
    AuditEvent,
    Base,
    ContractVersion,
    Dataset,
    DatasetHead,
    Issue,
    Snapshot,
    SnapshotRecord,
    Submission,
    Supplier,
    ValidationRun,
    Workspace,
)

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
