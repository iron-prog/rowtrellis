"""Historical comparison proposals and validation input fingerprints.

Revision ID: 20261224_0004
Revises: 20261224_0003
Create Date: 2026-12-24 05:52:24.362873
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261224_0004"
down_revision = "20261224_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "comparison_runs",
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("validation_run_id", sa.Uuid(), nullable=False),
        sa.Column("baseline_kind", sa.String(length=16), nullable=False),
        sa.Column("baseline_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("reference_comparison_id", sa.Uuid(), nullable=True),
        sa.Column("head_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("feed_mode", sa.String(length=16), nullable=False),
        sa.Column("engine_version", sa.String(length=32), nullable=False),
        sa.Column("staging_sha256", sa.String(length=64), nullable=False),
        sa.Column("contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("baseline_sha256", sa.String(length=64), nullable=False),
        sa.Column("projected_sha256", sa.String(length=64), nullable=False),
        sa.Column("baseline_count", sa.BigInteger(), nullable=False),
        sa.Column("incoming_count", sa.BigInteger(), nullable=False),
        sa.Column("projected_count", sa.BigInteger(), nullable=False),
        sa.Column("added", sa.BigInteger(), nullable=False),
        sa.Column("modified", sa.BigInteger(), nullable=False),
        sa.Column("removed", sa.BigInteger(), nullable=False),
        sa.Column("unchanged", sa.BigInteger(), nullable=False),
        sa.Column("carried", sa.BigInteger(), nullable=False),
        sa.Column("stored_change_count", sa.BigInteger(), nullable=False),
        sa.Column("field_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("projection_outcome", sa.String(length=16), nullable=False),
        sa.Column("projection_error_count", sa.BigInteger(), nullable=False),
        sa.Column("projection_warning_count", sa.BigInteger(), nullable=False),
        sa.Column("projection_info_count", sa.BigInteger(), nullable=False),
        sa.Column("projection_findings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(baseline_kind = 'initial' AND baseline_snapshot_id IS NULL AND reference_comparison_id IS NULL AND head_snapshot_id IS NULL AND feed_mode = 'full' AND baseline_count = 0) OR (baseline_kind = 'accepted' AND baseline_snapshot_id IS NOT NULL AND reference_comparison_id IS NULL) OR (baseline_kind = 'preview' AND baseline_snapshot_id IS NULL AND reference_comparison_id IS NOT NULL)",
            name=op.f("ck_comparison_runs_baseline_kind"),
        ),
        sa.CheckConstraint(
            "(feed_mode = 'full' AND carried = 0) OR (feed_mode = 'delta' AND removed = 0)",
            name=op.f("ck_comparison_runs_feed_mode"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(field_counts) = 'object'",
            name=op.f("ck_comparison_runs_field_counts_object"),
        ),
        sa.CheckConstraint(
            "projection_error_count >= 0 AND projection_warning_count >= 0 AND projection_info_count >= 0 AND jsonb_typeof(projection_findings) = 'array' AND jsonb_array_length(projection_findings) <= projection_error_count + projection_warning_count + projection_info_count AND ((projection_outcome = 'block' AND projection_error_count > 0) OR (projection_outcome = 'review' AND projection_error_count = 0 AND projection_warning_count > 0) OR (projection_outcome = 'pass' AND projection_error_count = 0 AND projection_warning_count = 0))",
            name=op.f("ck_comparison_runs_projection_outcome"),
        ),
        sa.CheckConstraint(
            "staging_sha256 ~ '^[0-9a-f]{64}$' AND contract_sha256 ~ '^[0-9a-f]{64}$' AND baseline_sha256 ~ '^[0-9a-f]{64}$' AND projected_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_comparison_runs_digests"),
        ),
        sa.CheckConstraint(
            "added >= 0 AND modified >= 0 AND removed >= 0 AND unchanged >= 0 AND carried >= 0 AND stored_change_count >= 0 AND stored_change_count <= added + modified + removed AND incoming_count = added + modified + unchanged AND baseline_count = removed + modified + unchanged + carried AND projected_count = added + modified + unchanged + carried",
            name=op.f("ck_comparison_runs_counts"),
        ),
        sa.CheckConstraint(
            "reference_comparison_id IS NULL OR reference_comparison_id <> id",
            name=op.f("ck_comparison_runs_not_self"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "baseline_snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name="fk_comparison_runs_baseline_snapshot",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "head_snapshot_id"],
            ["snapshots.dataset_id", "snapshots.id"],
            name="fk_comparison_runs_head_snapshot",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "reference_comparison_id"],
            ["comparison_runs.dataset_id", "comparison_runs.id"],
            name="fk_comparison_runs_reference",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "validation_run_id"],
            ["validation_runs.dataset_id", "validation_runs.id"],
            name=op.f("fk_comparison_runs_dataset_id_validation_runs"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_comparison_runs_dataset_id_datasets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comparison_runs")),
        sa.UniqueConstraint("dataset_id", "id", name="uq_comparison_runs_dataset_id_id"),
    )
    op.create_index(
        "ix_comparison_runs_dataset_created",
        "comparison_runs",
        ["dataset_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "comparison_changes",
        sa.Column("comparison_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.BigInteger(), nullable=False),
        sa.Column("record_key", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("changed_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "before_data", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "after_data", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("before_source_row", sa.BigInteger(), nullable=True),
        sa.Column("after_source_row", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "(before_data IS NULL AND before_source_row IS NULL OR before_data IS NOT NULL AND jsonb_typeof(before_data) = 'object' AND before_source_row IS NOT NULL AND before_source_row > 0) AND (after_data IS NULL AND after_source_row IS NULL OR after_data IS NOT NULL AND jsonb_typeof(after_data) = 'object' AND after_source_row IS NOT NULL AND after_source_row > 0)",
            name=op.f("ck_comparison_changes_row_shape"),
        ),
        sa.CheckConstraint(
            "(kind = 'added' AND before_data IS NULL AND after_data IS NOT NULL AND jsonb_array_length(changed_fields) = 0) OR (kind = 'removed' AND before_data IS NOT NULL AND after_data IS NULL AND jsonb_array_length(changed_fields) = 0) OR (kind = 'modified' AND before_data IS NOT NULL AND after_data IS NOT NULL AND jsonb_array_length(changed_fields) > 0)",
            name=op.f("ck_comparison_changes_change_kind"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(changed_fields) = 'array'",
            name=op.f("ck_comparison_changes_fields_array"),
        ),
        sa.CheckConstraint(
            "record_key ~ '^[0-9a-f]{64}$' AND ordinal >= 0",
            name=op.f("ck_comparison_changes_key_ordinal"),
        ),
        sa.ForeignKeyConstraint(
            ["comparison_id"],
            ["comparison_runs.id"],
            name=op.f("fk_comparison_changes_comparison_id_comparison_runs"),
        ),
        sa.PrimaryKeyConstraint("comparison_id", "ordinal", name=op.f("pk_comparison_changes")),
        sa.UniqueConstraint(
            "comparison_id", "record_key", name=op.f("uq_comparison_changes_comparison_id")
        ),
    )
    op.create_table(
        "comparison_records",
        sa.Column("comparison_id", sa.Uuid(), nullable=False),
        sa.Column("record_key", sa.String(length=64), nullable=False),
        sa.Column("source_row", sa.BigInteger(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(data) = 'object'", name=op.f("ck_comparison_records_data_object")
        ),
        sa.CheckConstraint(
            "record_key ~ '^[0-9a-f]{64}$'", name=op.f("ck_comparison_records_key_digest")
        ),
        sa.CheckConstraint("source_row > 0", name=op.f("ck_comparison_records_source_row")),
        sa.ForeignKeyConstraint(
            ["comparison_id"],
            ["comparison_runs.id"],
            name=op.f("fk_comparison_records_comparison_id_comparison_runs"),
        ),
        sa.PrimaryKeyConstraint("comparison_id", "record_key", name=op.f("pk_comparison_records")),
    )
    op.add_column(
        "validation_summaries", sa.Column("staging_sha256", sa.String(length=64), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_validation_summaries_staging_sha256"),
        "validation_summaries",
        "staging_sha256 IS NULL OR staging_sha256 ~ '^[0-9a-f]{64}$'",
    )
    op.execute("""
        CREATE FUNCTION dataguard_reject_comparison_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Comparison evidence is immutable; create a new comparison'
                USING ERRCODE = '23514';
        END;
        $$
    """)
    for table in ("comparison_runs", "comparison_records", "comparison_changes"):
        op.execute(
            f"CREATE TRIGGER comparison_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION dataguard_reject_comparison_mutation()"
        )


def downgrade() -> None:
    for table in ("comparison_runs", "comparison_records", "comparison_changes"):
        op.execute(f"DROP TRIGGER comparison_immutable ON {table}")
    op.execute("DROP FUNCTION dataguard_reject_comparison_mutation()")
    op.drop_constraint(
        op.f("ck_validation_summaries_staging_sha256"), "validation_summaries", type_="check"
    )
    op.drop_column("validation_summaries", "staging_sha256")
    op.drop_table("comparison_records")
    op.drop_table("comparison_changes")
    op.drop_index("ix_comparison_runs_dataset_created", table_name="comparison_runs")
    op.drop_table("comparison_runs")
