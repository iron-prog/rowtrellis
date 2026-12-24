"""Create ingestion batches and staged normalized records.

Revision ID: 20261224_0002
Revises: 20261224_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261224_0002"
down_revision = "20261224_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ingestion_batches",
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("file_format", sa.String(length=8), nullable=False),
        sa.Column("sheet", sa.String(length=31), nullable=True),
        sa.Column("headers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("blank_rows", sa.BigInteger(), nullable=False),
        sa.Column("invalid_rows", sa.BigInteger(), nullable=False),
        sa.Column("issue_count", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(file_format = 'csv' AND sheet IS NULL) OR "
            "(file_format = 'xlsx' AND sheet IS NOT NULL)",
            name=op.f("ck_ingestion_batches_format_sheet"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(headers) = 'array'", name=op.f("ck_ingestion_batches_headers_array")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(mapping) = 'object'", name=op.f("ck_ingestion_batches_mapping_object")
        ),
        sa.CheckConstraint(
            "row_count >= 0 AND blank_rows >= 0 AND invalid_rows >= 0 "
            "AND invalid_rows <= row_count AND issue_count >= invalid_rows",
            name=op.f("ck_ingestion_batches_counts"),
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["submissions.id"],
            name=op.f("fk_ingestion_batches_submission_id_submissions"),
        ),
        sa.PrimaryKeyConstraint("submission_id", name=op.f("pk_ingestion_batches")),
    )
    op.create_table(
        "normalized_records",
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("source_row", sa.BigInteger(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("findings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("source_row > 1", name=op.f("ck_normalized_records_source_row")),
        sa.CheckConstraint(
            "jsonb_typeof(data) = 'object'", name=op.f("ck_normalized_records_data_object")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(findings) = 'array'", name=op.f("ck_normalized_records_findings_array")
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["ingestion_batches.submission_id"],
            name=op.f("fk_normalized_records_submission_id_ingestion_batches"),
        ),
        sa.PrimaryKeyConstraint("submission_id", "source_row", name=op.f("pk_normalized_records")),
    )


def downgrade() -> None:
    op.drop_table("normalized_records")
    op.drop_table("ingestion_batches")
