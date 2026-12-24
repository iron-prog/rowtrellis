"""Phase 1 data model: immutable-by-design lineage, enforced relational integrity.

The database enforces reference consistency and basic domains. Later services
must enforce authorization, state transitions and immutable record policy.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class Identity:
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)


class Created:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Workspace(Identity, Created, Base):
    __tablename__ = "workspaces"
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)


class Supplier(Identity, Created, Base):
    __tablename__ = "suppliers"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)


class Dataset(Identity, Created, Base):
    __tablename__ = "datasets"
    supplier_id: Mapped[UUID] = mapped_column(ForeignKey("suppliers.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    __table_args__ = (UniqueConstraint("supplier_id", "slug"),)


class ContractVersion(Identity, Created, Base):
    __tablename__ = "contract_versions"
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        UniqueConstraint("dataset_id", "version"),
        UniqueConstraint("dataset_id", "id", name="uq_contract_versions_dataset_id_id"),
        CheckConstraint("version > 0", name="positive_version"),
        CheckConstraint("jsonb_typeof(rules) = 'object'", name="rules_object"),
    )


class Submission(Identity, Created, Base):
    __tablename__ = "submissions"
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    feed_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="received")
    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_submissions_dataset_id_id"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
        CheckConstraint("byte_size > 0", name="positive_bytes"),
        CheckConstraint("feed_mode IN ('full', 'delta')", name="feed_mode"),
        CheckConstraint(
            "status IN ('received','validating','blocked','review','ready','accepted','failed')",
            name="status",
        ),
        Index("ix_submissions_dataset_created", "dataset_id", "created_at"),
    )


class ValidationRun(Identity, Created, Base):
    __tablename__ = "validation_runs"
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), nullable=False)
    submission_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    contract_version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    baseline_snapshot_id: Mapped[UUID | None] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued")
    outcome: Mapped[str | None] = mapped_column(String(16))
    row_count: Mapped[int | None] = mapped_column(BigInteger)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_validation_runs_dataset_id_id"),
        UniqueConstraint("id", "status", "outcome", name="uq_validation_runs_result"),
        ForeignKeyConstraint(
            ["dataset_id", "submission_id"], ["submissions.dataset_id", "submissions.id"]
        ),
        ForeignKeyConstraint(
            ["dataset_id", "contract_version_id"],
            ["contract_versions.dataset_id", "contract_versions.id"],
        ),
        ForeignKeyConstraint(
            ["dataset_id", "baseline_snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name="fk_validation_runs_baseline_snapshot",
            use_alter=True,
        ),
        CheckConstraint("status IN ('queued','running','succeeded','failed')", name="status"),
        CheckConstraint("outcome IS NULL OR outcome IN ('pass','review','block')", name="outcome"),
        CheckConstraint("row_count IS NULL OR row_count >= 0", name="row_count"),
        CheckConstraint(
            "(status = 'succeeded' AND outcome IS NOT NULL AND finished_at IS NOT NULL "
            "AND row_count IS NOT NULL) OR "
            "(status = 'failed' AND outcome IS NULL AND finished_at IS NOT NULL) OR "
            "(status IN ('queued','running') AND outcome IS NULL AND finished_at IS NULL)",
            name="result_state",
        ),
        Index("ix_validation_runs_submission", "submission_id"),
    )


class Issue(Identity, Created, Base):
    __tablename__ = "issues"
    validation_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("validation_runs.id"), nullable=False
    )
    severity: Mapped[str] = mapped_column(String(12), nullable=False)
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    row_number: Mapped[int | None] = mapped_column(BigInteger)
    field: Mapped[str | None] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    __table_args__ = (
        CheckConstraint("severity IN ('error','warning','info')", name="severity"),
        CheckConstraint("row_number IS NULL OR row_number > 0", name="row_number"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_object"),
        Index("ix_issues_run_severity", "validation_run_id", "severity"),
    )


class Approval(Identity, Created, Base):
    __tablename__ = "approvals"
    validation_run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, unique=True)
    run_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="succeeded")
    run_outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    actor: Mapped[str] = mapped_column(String(160), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("decision IN ('approved','rejected')", name="decision"),
        ForeignKeyConstraint(
            ["validation_run_id", "run_status", "run_outcome"],
            ["validation_runs.id", "validation_runs.status", "validation_runs.outcome"],
        ),
        CheckConstraint("run_status = 'succeeded'", name="completed_run"),
        CheckConstraint(
            "decision = 'rejected' OR run_outcome IN ('pass','review')", name="no_blocked_approval"
        ),
        # Allows the snapshot to reference an explicitly approved run, not merely any run.
        UniqueConstraint("validation_run_id", "decision", name="uq_approvals_run_decision"),
    )


class Snapshot(Identity, Created, Base):
    __tablename__ = "snapshots"
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), nullable=False)
    validation_run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, unique=True)
    approval_decision: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="approved"
    )
    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_snapshots_dataset_id_id"),
        ForeignKeyConstraint(
            ["dataset_id", "validation_run_id"],
            ["validation_runs.dataset_id", "validation_runs.id"],
        ),
        ForeignKeyConstraint(
            ["validation_run_id", "approval_decision"],
            ["approvals.validation_run_id", "approvals.decision"],
        ),
        CheckConstraint("approval_decision = 'approved'", name="approved_only"),
    )


class SnapshotRecord(Base):
    __tablename__ = "snapshot_records"
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id"), primary_key=True)
    record_key: Mapped[str] = mapped_column(String(512), primary_key=True)
    source_row: Mapped[int] = mapped_column(BigInteger, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        CheckConstraint("source_row > 0", name="source_row"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="data_object"),
        CheckConstraint("length(record_key) > 0", name="nonempty_key"),
    )


class DatasetHead(Base):
    """One current accepted snapshot per dataset; no circular dataset FK."""

    __tablename__ = "dataset_heads"
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), primary_key=True)
    snapshot_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "snapshot_id"], ["snapshots.dataset_id", "snapshots.id"]
        ),
    )


class AuditEvent(Identity, Created, Base):
    __tablename__ = "audit_events"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    actor: Mapped[str] = mapped_column(String(160), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_id: Mapped[UUID | None] = mapped_column(Uuid)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    __table_args__ = (
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_object"),
        Index("ix_audit_events_workspace_created", "workspace_id", "created_at"),
    )


class IngestionBatch(Created, Base):
    """One completed normalization batch per uploaded submission."""

    __tablename__ = "ingestion_batches"
    submission_id: Mapped[UUID] = mapped_column(ForeignKey("submissions.id"), primary_key=True)
    file_format: Mapped[str] = mapped_column(String(8), nullable=False)
    sheet: Mapped[str | None] = mapped_column(String(31))
    headers: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    mapping: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    row_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    blank_rows: Mapped[int] = mapped_column(BigInteger, nullable=False)
    invalid_rows: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issue_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    __table_args__ = (
        CheckConstraint(
            "(file_format = 'csv' AND sheet IS NULL) OR "
            "(file_format = 'xlsx' AND sheet IS NOT NULL)",
            name="format_sheet",
        ),
        CheckConstraint("jsonb_typeof(headers) = 'array'", name="headers_array"),
        CheckConstraint("jsonb_typeof(mapping) = 'object'", name="mapping_object"),
        CheckConstraint(
            "row_count >= 0 AND blank_rows >= 0 AND invalid_rows >= 0 "
            "AND invalid_rows <= row_count AND issue_count >= invalid_rows",
            name="counts",
        ),
    )


class NormalizedRecord(Base):
    """Source rows only; these records are never accepted snapshots."""

    __tablename__ = "normalized_records"
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("ingestion_batches.submission_id"), primary_key=True
    )
    source_row: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    findings: Mapped[list[dict[str, str]]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        CheckConstraint("source_row > 1", name="source_row"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="data_object"),
        CheckConstraint("jsonb_typeof(findings) = 'array'", name="findings_array"),
    )


class ValidationSummary(Base):
    """Versioned engine metadata and totals, including unretained findings."""

    __tablename__ = "validation_summaries"
    validation_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("validation_runs.id"), primary_key=True
    )
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    error_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    warning_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    info_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stored_issue_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    __table_args__ = (
        CheckConstraint("length(engine_version) > 0", name="engine_version"),
        CheckConstraint("contract_sha256 ~ '^[0-9a-f]{64}$'", name="contract_sha256"),
        CheckConstraint(
            "error_count >= 0 AND warning_count >= 0 AND info_count >= 0 "
            "AND stored_issue_count >= 0 "
            "AND stored_issue_count <= error_count + warning_count + info_count",
            name="counts",
        ),
    )
