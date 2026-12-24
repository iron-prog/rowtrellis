"""create foundation schema

Revision ID: 20261224_0001
Revises:
Create Date: 2026-12-24 05:03:13.836414
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261224_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspaces")),
        sa.UniqueConstraint("slug", name=op.f("uq_workspaces_slug")),
    )
    op.create_table(
        "audit_events",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("actor", sa.String(length=160), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("entity_type", sa.String(length=80), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name=op.f("ck_audit_events_details_object")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_audit_events_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index(
        "ix_audit_events_workspace_created",
        "audit_events",
        ["workspace_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "suppliers",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name=op.f("fk_suppliers_workspace_id_workspaces")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suppliers")),
        sa.UniqueConstraint("workspace_id", "name", name=op.f("uq_suppliers_workspace_id")),
    )
    op.create_table(
        "datasets",
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"], ["suppliers.id"], name=op.f("fk_datasets_supplier_id_suppliers")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datasets")),
        sa.UniqueConstraint("supplier_id", "slug", name=op.f("uq_datasets_supplier_id")),
    )
    op.create_table(
        "contract_versions",
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("rules", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(rules) = 'object'", name=op.f("ck_contract_versions_rules_object")
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_contract_versions_positive_version")),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_contract_versions_dataset_id_datasets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract_versions")),
        sa.UniqueConstraint("dataset_id", "id", name="uq_contract_versions_dataset_id_id"),
        sa.UniqueConstraint("dataset_id", "version", name=op.f("uq_contract_versions_dataset_id")),
    )
    op.create_table(
        "submissions",
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("feed_mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="received", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("feed_mode IN ('full', 'delta')", name=op.f("ck_submissions_feed_mode")),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_submissions_sha256_hex")),
        sa.CheckConstraint(
            "status IN ('received','validating','blocked','review','ready','accepted','failed')",
            name=op.f("ck_submissions_status"),
        ),
        sa.CheckConstraint("byte_size > 0", name=op.f("ck_submissions_positive_bytes")),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_submissions_dataset_id_datasets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submissions")),
        sa.UniqueConstraint("dataset_id", "id", name="uq_submissions_dataset_id_id"),
    )
    op.create_index(
        "ix_submissions_dataset_created", "submissions", ["dataset_id", "created_at"], unique=False
    )
    op.create_table(
        "validation_runs",
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("contract_version_id", sa.Uuid(), nullable=False),
        sa.Column("baseline_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("row_count", sa.BigInteger(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'succeeded' AND outcome IS NOT NULL AND finished_at IS NOT NULL AND row_count IS NOT NULL) OR (status = 'failed' AND outcome IS NULL AND finished_at IS NOT NULL) OR (status IN ('queued','running') AND outcome IS NULL AND finished_at IS NULL)",
            name=op.f("ck_validation_runs_result_state"),
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('pass','review','block')",
            name=op.f("ck_validation_runs_outcome"),
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed')",
            name=op.f("ck_validation_runs_status"),
        ),
        sa.CheckConstraint(
            "row_count IS NULL OR row_count >= 0", name=op.f("ck_validation_runs_row_count")
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "contract_version_id"],
            ["contract_versions.dataset_id", "contract_versions.id"],
            name=op.f("fk_validation_runs_dataset_id_contract_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "submission_id"],
            ["submissions.dataset_id", "submissions.id"],
            name=op.f("fk_validation_runs_dataset_id_submissions"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_validation_runs_dataset_id_datasets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_validation_runs")),
        sa.UniqueConstraint("dataset_id", "id", name="uq_validation_runs_dataset_id_id"),
        sa.UniqueConstraint("id", "status", "outcome", name="uq_validation_runs_result"),
    )
    op.create_index(
        "ix_validation_runs_submission", "validation_runs", ["submission_id"], unique=False
    )
    op.create_table(
        "approvals",
        sa.Column("validation_run_id", sa.Uuid(), nullable=False),
        sa.Column("run_status", sa.String(length=16), server_default="succeeded", nullable=False),
        sa.Column("run_outcome", sa.String(length=16), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("actor", sa.String(length=160), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "decision IN ('approved','rejected')", name=op.f("ck_approvals_decision")
        ),
        sa.ForeignKeyConstraint(
            ["validation_run_id", "run_status", "run_outcome"],
            ["validation_runs.id", "validation_runs.status", "validation_runs.outcome"],
            name=op.f("fk_approvals_validation_run_id_validation_runs"),
        ),
        sa.CheckConstraint("run_status = 'succeeded'", name=op.f("ck_approvals_completed_run")),
        sa.CheckConstraint(
            "decision = 'rejected' OR run_outcome IN ('pass','review')",
            name=op.f("ck_approvals_no_blocked_approval"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approvals")),
        sa.UniqueConstraint("validation_run_id", "decision", name="uq_approvals_run_decision"),
        sa.UniqueConstraint("validation_run_id", name=op.f("uq_approvals_validation_run_id")),
    )
    op.create_table(
        "issues",
        sa.Column("validation_run_id", sa.Uuid(), nullable=False),
        sa.Column("severity", sa.String(length=12), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("row_number", sa.BigInteger(), nullable=True),
        sa.Column("field", sa.String(length=200), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name=op.f("ck_issues_details_object")
        ),
        sa.CheckConstraint(
            "severity IN ('error','warning','info')", name=op.f("ck_issues_severity")
        ),
        sa.CheckConstraint(
            "row_number IS NULL OR row_number > 0", name=op.f("ck_issues_row_number")
        ),
        sa.ForeignKeyConstraint(
            ["validation_run_id"],
            ["validation_runs.id"],
            name=op.f("fk_issues_validation_run_id_validation_runs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_issues")),
    )
    op.create_index(
        "ix_issues_run_severity", "issues", ["validation_run_id", "severity"], unique=False
    )
    op.create_table(
        "snapshots",
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("validation_run_id", sa.Uuid(), nullable=False),
        sa.Column(
            "approval_decision", sa.String(length=16), server_default="approved", nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "approval_decision = 'approved'", name=op.f("ck_snapshots_approved_only")
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "validation_run_id"],
            ["validation_runs.dataset_id", "validation_runs.id"],
            name=op.f("fk_snapshots_dataset_id_validation_runs"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_snapshots_dataset_id_datasets")
        ),
        sa.ForeignKeyConstraint(
            ["validation_run_id", "approval_decision"],
            ["approvals.validation_run_id", "approvals.decision"],
            name=op.f("fk_snapshots_validation_run_id_approvals"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_snapshots")),
        sa.UniqueConstraint("dataset_id", "id", name="uq_snapshots_dataset_id_id"),
        sa.UniqueConstraint("validation_run_id", name=op.f("uq_snapshots_validation_run_id")),
    )
    op.create_table(
        "dataset_heads",
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name=op.f("fk_dataset_heads_dataset_id_snapshots"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_dataset_heads_dataset_id_datasets")
        ),
        sa.PrimaryKeyConstraint("dataset_id", name=op.f("pk_dataset_heads")),
    )
    op.create_table(
        "snapshot_records",
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("record_key", sa.String(length=512), nullable=False),
        sa.Column("source_row", sa.BigInteger(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(data) = 'object'", name=op.f("ck_snapshot_records_data_object")
        ),
        sa.CheckConstraint("length(record_key) > 0", name=op.f("ck_snapshot_records_nonempty_key")),
        sa.CheckConstraint("source_row > 0", name=op.f("ck_snapshot_records_source_row")),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshots.id"],
            name=op.f("fk_snapshot_records_snapshot_id_snapshots"),
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "record_key", name=op.f("pk_snapshot_records")),
    )
    op.create_foreign_key(
        "fk_validation_runs_baseline_snapshot",
        "validation_runs",
        "snapshots",
        ["dataset_id", "baseline_snapshot_id"],
        ["dataset_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_validation_runs_baseline_snapshot", "validation_runs", type_="foreignkey"
    )
    op.drop_table("snapshot_records")
    op.drop_table("dataset_heads")
    op.drop_table("snapshots")
    op.drop_index("ix_issues_run_severity", table_name="issues")
    op.drop_table("issues")
    op.drop_table("approvals")
    op.drop_index("ix_validation_runs_submission", table_name="validation_runs")
    op.drop_table("validation_runs")
    op.drop_index("ix_submissions_dataset_created", table_name="submissions")
    op.drop_table("submissions")
    op.drop_table("contract_versions")
    op.drop_table("datasets")
    op.drop_table("suppliers")
    op.drop_index("ix_audit_events_workspace_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_table("workspaces")
