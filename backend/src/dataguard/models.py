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
    LargeBinary,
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
    latest_validation_run_id: Mapped[UUID | None] = mapped_column(Uuid)
    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_submissions_dataset_id_id"),
        ForeignKeyConstraint(
            ["id", "latest_validation_run_id"],
            ["validation_runs.submission_id", "validation_runs.id"],
            name="fk_submissions_latest_validation",
            use_alter=True,
        ),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
        CheckConstraint("byte_size > 0", name="positive_bytes"),
        CheckConstraint("feed_mode IN ('full', 'delta')", name="feed_mode"),
        CheckConstraint(
            "status IN ('received','validating','blocked','review','ready',"
            "'accepted','rejected','failed')",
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
        UniqueConstraint("submission_id", "id", name="uq_validation_runs_submission_id_id"),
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
    # Nullable for existing pre-Phase 5 rows; all new service decisions identify the submission.
    submission_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    comparison_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    projection_outcome: Mapped[str | None] = mapped_column(String(16))
    warnings_acknowledged: Mapped[bool | None] = mapped_column()
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "validation_run_id"],
            ["validation_runs.submission_id", "validation_runs.id"],
            name="fk_approvals_submission_run",
        ),
        ForeignKeyConstraint(
            ["comparison_id", "validation_run_id", "projection_outcome"],
            [
                "comparison_runs.id",
                "comparison_runs.validation_run_id",
                "comparison_runs.projection_outcome",
            ],
            name="fk_approvals_comparison_result",
            use_alter=True,
        ),
        UniqueConstraint(
            "validation_run_id",
            "comparison_id",
            "decision",
            name="uq_approvals_comparison_decision",
        ),
        CheckConstraint(
            "(submission_id IS NULL AND comparison_id IS NULL AND projection_outcome IS NULL "
            "AND warnings_acknowledged IS NULL) OR (submission_id IS NOT NULL "
            "AND warnings_acknowledged IS NOT NULL AND length(btrim(actor)) > 0 "
            "AND (note IS NULL OR length(note) BETWEEN 1 AND 2000) "
            "AND ((comparison_id IS NULL AND projection_outcome IS NULL) OR "
            "(comparison_id IS NOT NULL AND projection_outcome IS NOT NULL)) "
            "AND ((decision = 'rejected' AND note IS NOT NULL AND NOT warnings_acknowledged) OR "
            "(decision = 'approved' AND comparison_id IS NOT NULL "
            "AND projection_outcome IN ('pass','review') AND "
            "((run_outcome = 'review' OR projection_outcome = 'review') "
            "= warnings_acknowledged) AND (NOT warnings_acknowledged OR note IS NOT NULL))))",
            name="workflow_decision",
        ),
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
    comparison_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    parent_snapshot_id: Mapped[UUID | None] = mapped_column(Uuid)
    version: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_snapshots_dataset_id_id"),
        UniqueConstraint("dataset_id", "version", name="uq_snapshots_dataset_version"),
        ForeignKeyConstraint(
            ["validation_run_id", "comparison_id", "approval_decision"],
            ["approvals.validation_run_id", "approvals.comparison_id", "approvals.decision"],
            name="fk_snapshots_comparison_approval",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["dataset_id", "parent_snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name="fk_snapshots_parent",
        ),
        CheckConstraint(
            "(comparison_id IS NULL AND parent_snapshot_id IS NULL AND version IS NULL) OR "
            "(comparison_id IS NOT NULL AND version IS NOT NULL AND "
            "((version = 1 AND parent_snapshot_id IS NULL) OR "
            "(version > 1 AND parent_snapshot_id IS NOT NULL AND parent_snapshot_id <> id)))",
            name="version_lineage",
        ),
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
    dataset_id: Mapped[UUID | None] = mapped_column(Uuid)
    source_submission_id: Mapped[UUID | None] = mapped_column(Uuid)
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name="fk_snapshot_records_dataset_snapshot",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "source_submission_id"],
            ["submissions.dataset_id", "submissions.id"],
            name="fk_snapshot_records_dataset_submission",
        ),
        ForeignKeyConstraint(
            ["source_submission_id", "source_row"],
            ["normalized_records.submission_id", "normalized_records.source_row"],
            name="fk_snapshot_records_source",
        ),
        CheckConstraint(
            "(dataset_id IS NULL AND source_submission_id IS NULL) OR "
            "(dataset_id IS NOT NULL AND source_submission_id IS NOT NULL AND source_row > 1 "
            "AND record_key ~ '^[0-9a-f]{64}$')",
            name="source_lineage",
        ),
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
    staging_sha256: Mapped[str | None] = mapped_column(String(64))
    error_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    warning_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    info_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stored_issue_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    __table_args__ = (
        CheckConstraint("length(engine_version) > 0", name="engine_version"),
        CheckConstraint("contract_sha256 ~ '^[0-9a-f]{64}$'", name="contract_sha256"),
        CheckConstraint(
            "staging_sha256 IS NULL OR staging_sha256 ~ '^[0-9a-f]{64}$'", name="staging_sha256"
        ),
        CheckConstraint(
            "error_count >= 0 AND warning_count >= 0 AND info_count >= 0 "
            "AND stored_issue_count >= 0 "
            "AND stored_issue_count <= error_count + warning_count + info_count",
            name="counts",
        ),
    )


class ComparisonRun(Identity, Created, Base):
    """Immutable proposal, not an approval or accepted dataset head."""

    __tablename__ = "comparison_runs"
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), nullable=False)
    validation_run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    baseline_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    baseline_snapshot_id: Mapped[UUID | None] = mapped_column(Uuid)
    reference_comparison_id: Mapped[UUID | None] = mapped_column(Uuid)
    head_snapshot_id: Mapped[UUID | None] = mapped_column(Uuid)
    feed_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    staging_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    baseline_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    projected_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    baseline_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    incoming_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    projected_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    added: Mapped[int] = mapped_column(BigInteger, nullable=False)
    modified: Mapped[int] = mapped_column(BigInteger, nullable=False)
    removed: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unchanged: Mapped[int] = mapped_column(BigInteger, nullable=False)
    carried: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stored_change_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    field_counts: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False)
    projection_outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    projection_error_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    projection_warning_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    projection_info_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    projection_findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_comparison_runs_dataset_id_id"),
        UniqueConstraint(
            "id", "validation_run_id", "projection_outcome", name="uq_comparison_runs_result"
        ),
        ForeignKeyConstraint(
            ["dataset_id", "validation_run_id"],
            ["validation_runs.dataset_id", "validation_runs.id"],
        ),
        ForeignKeyConstraint(
            ["dataset_id", "baseline_snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name="fk_comparison_runs_baseline_snapshot",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "head_snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name="fk_comparison_runs_head_snapshot",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "reference_comparison_id"],
            ["comparison_runs.dataset_id", "comparison_runs.id"],
            name="fk_comparison_runs_reference",
        ),
        CheckConstraint(
            "(baseline_kind = 'initial' AND baseline_snapshot_id IS NULL "
            "AND reference_comparison_id IS NULL AND head_snapshot_id IS NULL AND "
            "feed_mode = 'full' AND baseline_count = 0) OR "
            "(baseline_kind = 'accepted' AND baseline_snapshot_id IS NOT NULL AND "
            "reference_comparison_id IS NULL) OR "
            "(baseline_kind = 'preview' AND baseline_snapshot_id IS NULL AND "
            "reference_comparison_id IS NOT NULL)",
            name="baseline_kind",
        ),
        CheckConstraint(
            "reference_comparison_id IS NULL OR reference_comparison_id <> id", name="not_self"
        ),
        CheckConstraint(
            "(feed_mode = 'full' AND carried = 0) OR (feed_mode = 'delta' AND removed = 0)",
            name="feed_mode",
        ),
        CheckConstraint(
            "added >= 0 AND modified >= 0 AND removed >= 0 AND unchanged >= 0 AND carried >= 0 "
            "AND stored_change_count >= 0 AND stored_change_count <= added + modified + removed "
            "AND incoming_count = added + modified + unchanged "
            "AND baseline_count = removed + modified + unchanged + carried "
            "AND projected_count = added + modified + unchanged + carried",
            name="counts",
        ),
        CheckConstraint("jsonb_typeof(field_counts) = 'object'", name="field_counts_object"),
        CheckConstraint(
            "projection_error_count >= 0 AND projection_warning_count >= 0 AND "
            "projection_info_count >= 0 "
            "AND jsonb_typeof(projection_findings) = 'array' "
            "AND jsonb_array_length(projection_findings) <= projection_error_count + "
            "projection_warning_count + projection_info_count "
            "AND ((projection_outcome = 'block' AND projection_error_count > 0) OR "
            "(projection_outcome = 'review' AND projection_error_count = 0 AND "
            "projection_warning_count > 0) OR "
            "(projection_outcome = 'pass' AND projection_error_count = 0 AND "
            "projection_warning_count = 0))",
            name="projection_outcome",
        ),
        CheckConstraint(
            "staging_sha256 ~ '^[0-9a-f]{64}$' AND contract_sha256 ~ '^[0-9a-f]{64}$' "
            "AND baseline_sha256 ~ '^[0-9a-f]{64}$' AND projected_sha256 ~ '^[0-9a-f]{64}$'",
            name="digests",
        ),
        Index("ix_comparison_runs_dataset_created", "dataset_id", "created_at"),
        Index("ix_comparison_runs_validation_created", "validation_run_id", "created_at", "id"),
    )


class ComparisonRecord(Base):
    __tablename__ = "comparison_records"
    comparison_id: Mapped[UUID] = mapped_column(ForeignKey("comparison_runs.id"), primary_key=True)
    record_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_row: Mapped[int] = mapped_column(BigInteger, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        CheckConstraint("record_key ~ '^[0-9a-f]{64}$'", name="key_digest"),
        CheckConstraint("source_row > 0", name="source_row"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="data_object"),
    )


class ComparisonChange(Base):
    __tablename__ = "comparison_changes"
    comparison_id: Mapped[UUID] = mapped_column(ForeignKey("comparison_runs.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    record_key: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    changed_fields: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    before_source_row: Mapped[int | None] = mapped_column(BigInteger)
    after_source_row: Mapped[int | None] = mapped_column(BigInteger)
    __table_args__ = (
        UniqueConstraint("comparison_id", "record_key"),
        CheckConstraint("record_key ~ '^[0-9a-f]{64}$' AND ordinal >= 0", name="key_ordinal"),
        CheckConstraint("jsonb_typeof(changed_fields) = 'array'", name="fields_array"),
        CheckConstraint(
            "(before_data IS NULL AND before_source_row IS NULL OR before_data IS NOT "
            "NULL AND jsonb_typeof(before_data) = 'object' AND before_source_row IS NOT "
            "NULL AND before_source_row > 0) "
            "AND (after_data IS NULL AND after_source_row IS NULL OR after_data IS NOT "
            "NULL AND jsonb_typeof(after_data) = 'object' AND after_source_row IS NOT "
            "NULL AND after_source_row > 0)",
            name="row_shape",
        ),
        CheckConstraint(
            "(kind = 'added' AND before_data IS NULL AND after_data IS NOT NULL AND "
            "jsonb_array_length(changed_fields) = 0) OR "
            "(kind = 'removed' AND before_data IS NOT NULL AND after_data IS NULL AND "
            "jsonb_array_length(changed_fields) = 0) OR "
            "(kind = 'modified' AND before_data IS NOT NULL AND after_data IS NOT NULL "
            "AND jsonb_array_length(changed_fields) > 0)",
            name="change_kind",
        ),
    )


class Account(Identity, Created, Base):
    """Installation-wide login identity; permissions are workspace memberships."""

    __tablename__ = "accounts"
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(160), nullable=False)
    active: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failure_window_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("username ~ '^[a-z0-9][a-z0-9._-]{2,63}$'", name="username"),
        CheckConstraint("length(btrim(display_name)) > 0", name="display_name"),
        CheckConstraint("failed_attempts BETWEEN 0 AND 5", name="failed_attempts"),
        CheckConstraint(
            "(failed_attempts = 0 AND failure_window_at IS NULL) OR "
            "(failed_attempts > 0 AND failure_window_at IS NOT NULL)",
            name="failure_window",
        ),
    )


class WorkspaceMember(Created, Base):
    __tablename__ = "workspace_members"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    __table_args__ = (
        CheckConstraint("role IN ('admin','contributor','reviewer','viewer')", name="role"),
        Index("ix_workspace_members_account", "account_id", "workspace_id"),
    )


class AuthSession(Identity, Created, Base):
    __tablename__ = "auth_sessions"
    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name="token_digest"),
        CheckConstraint("expires_at > created_at", name="expiry"),
        Index("ix_auth_sessions_account_expiry", "account_id", "expires_at"),
    )


class WorkspaceInvitation(Identity, Created, Base):
    """Single-use enrollment of a new installation identity."""

    __tablename__ = "workspace_invitations"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    issuer_id: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id"))
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_account_id: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id"))
    __table_args__ = (
        CheckConstraint("username ~ '^[a-z0-9][a-z0-9._-]{2,63}$'", name="username"),
        CheckConstraint("length(btrim(display_name)) > 0", name="display_name"),
        CheckConstraint("role IN ('admin','contributor','reviewer','viewer')", name="role"),
        CheckConstraint("issuer_id IS NOT NULL OR role = 'admin'", name="initial_admin"),
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name="token_digest"),
        CheckConstraint("expires_at > created_at", name="expiry"),
        CheckConstraint("(accepted_at IS NULL) = (accepted_account_id IS NULL)", name="acceptance"),
        CheckConstraint(
            "accepted_at IS NULL OR (revoked_at IS NULL AND accepted_at < expires_at)",
            name="terminal_state",
        ),
        Index("ix_workspace_invitations_workspace_created", "workspace_id", "created_at", "id"),
    )


class JobSchedule(Identity, Created, Base):
    __tablename__ = "job_schedules"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(32))
    __table_args__ = (
        UniqueConstraint("workspace_id", "dataset_id", name="uq_job_schedules_workspace_dataset"),
        UniqueConstraint("workspace_id", "dataset_id", "id", name="uq_job_schedules_scope_id"),
        CheckConstraint("interval_minutes BETWEEN 1 AND 10080", name="interval"),
        CheckConstraint(
            "last_status IS NULL OR last_status IN "
            "('queued','busy','no_pending','no_contract','owner_revoked','capacity')",
            name="dispatch_status",
        ),
        Index("ix_job_schedules_due", "next_run_at", "id", postgresql_where=text("enabled")),
    )


class ProcessingJob(Identity, Created, Base):
    __tablename__ = "processing_jobs"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id"), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    request_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    upload_bytes: Mapped[bytes | None] = mapped_column(LargeBinary)
    schedule_id: Mapped[UUID | None] = mapped_column(Uuid)
    target_submission_id: Mapped[UUID | None] = mapped_column(Uuid)
    target_contract_id: Mapped[UUID | None] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_token: Mapped[UUID | None] = mapped_column(Uuid)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("workspace_id", "request_id", name="uq_processing_jobs_request"),
        ForeignKeyConstraint(
            ["workspace_id", "dataset_id", "schedule_id"],
            ["job_schedules.workspace_id", "job_schedules.dataset_id", "job_schedules.id"],
            name="fk_processing_jobs_schedule_scope",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "target_submission_id"],
            ["submissions.dataset_id", "submissions.id"],
            name="fk_processing_jobs_target_submission",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "target_contract_id"],
            ["contract_versions.dataset_id", "contract_versions.id"],
            name="fk_processing_jobs_target_contract",
        ),
        CheckConstraint(
            "(kind IN ('validate','process') AND target_submission_id IS NOT NULL "
            "AND target_contract_id IS NOT NULL) OR "
            "(kind NOT IN ('validate','process') AND target_submission_id IS NULL "
            "AND target_contract_id IS NULL)",
            name="validation_targets",
        ),
        CheckConstraint("kind IN ('ingest','validate','compare','approve','process')", name="kind"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')", name="status"
        ),
        CheckConstraint("request_sha256 ~ '^[0-9a-f]{64}$'", name="request_digest"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload"),
        CheckConstraint("result IS NULL OR jsonb_typeof(result) = 'object'", name="result"),
        CheckConstraint(
            "max_attempts BETWEEN 1 AND 10 AND attempts BETWEEN 0 AND max_attempts",
            name="attempt_bounds",
        ),
        CheckConstraint(
            "(status = 'running' AND lease_token IS NOT NULL AND lease_until IS NOT NULL "
            "AND started_at IS NOT NULL AND attempts > 0) OR "
            "(status != 'running' AND lease_token IS NULL AND lease_until IS NULL)",
            name="lease_state",
        ),
        CheckConstraint(
            "(status IN ('queued','running') AND finished_at IS NULL AND result IS NULL) OR "
            "(status = 'succeeded' AND finished_at IS NOT NULL AND result IS NOT NULL "
            "AND error_code IS NULL) OR "
            "(status IN ('failed','cancelled') AND finished_at IS NOT NULL AND result IS NULL "
            "AND error_code IS NOT NULL)",
            name="terminal_state",
        ),
        CheckConstraint(
            "(kind = 'ingest' AND status IN ('queued','running') AND upload_bytes IS NOT NULL "
            "AND octet_length(upload_bytes) BETWEEN 1 AND 10485760) OR "
            "((kind != 'ingest' OR status IN ('succeeded','failed','cancelled')) "
            "AND upload_bytes IS NULL)",
            name="upload_lifecycle",
        ),
        CheckConstraint(
            "status IN ('queued','running') OR payload = '{}'::jsonb", name="terminal_payload"
        ),
        CheckConstraint("schedule_id IS NULL OR kind = 'process'", name="scheduled_kind"),
        Index(
            "ix_processing_jobs_due",
            "available_at",
            "created_at",
            "id",
            postgresql_where=text("status = 'queued'"),
        ),
        Index(
            "ix_processing_jobs_lease",
            "lease_until",
            "id",
            postgresql_where=text("status = 'running'"),
        ),
        Index("ix_processing_jobs_workspace", "workspace_id", "created_at", "id"),
        Index(
            "ix_processing_jobs_active_workspace",
            "workspace_id",
            postgresql_where=text("status IN ('queued','running')"),
        ),
        Index(
            "ix_processing_jobs_schedule",
            "schedule_id",
            postgresql_where=text("status IN ('queued','running')"),
        ),
        Index(
            "ix_processing_jobs_schedule_target",
            "schedule_id",
            "target_submission_id",
            "target_contract_id",
            postgresql_where=text("schedule_id IS NOT NULL"),
        ),
    )


class ProcessingNode(Identity, Created, Base):
    __tablename__ = "processing_nodes"
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        CheckConstraint("kind IN ('worker','scheduler')", name="kind"),
        Index("ix_processing_nodes_seen", "kind", "last_seen_at"),
    )
