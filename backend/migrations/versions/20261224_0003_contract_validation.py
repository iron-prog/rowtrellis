"""Persist validation summaries and make contract versions immutable.

Revision ID: 20261224_0003
Revises: 20261224_0002
"""

import sqlalchemy as sa
from alembic import op

revision = "20261224_0003"
down_revision = "20261224_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "validation_summaries",
        sa.Column("validation_run_id", sa.Uuid(), nullable=False),
        sa.Column("engine_version", sa.String(length=32), nullable=False),
        sa.Column("contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("error_count", sa.BigInteger(), nullable=False),
        sa.Column("warning_count", sa.BigInteger(), nullable=False),
        sa.Column("info_count", sa.BigInteger(), nullable=False),
        sa.Column("stored_issue_count", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "length(engine_version) > 0", name=op.f("ck_validation_summaries_engine_version")
        ),
        sa.CheckConstraint(
            "contract_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_validation_summaries_contract_sha256"),
        ),
        sa.CheckConstraint(
            "error_count >= 0 AND warning_count >= 0 AND info_count >= 0 "
            "AND stored_issue_count >= 0 "
            "AND stored_issue_count <= error_count + warning_count + info_count",
            name=op.f("ck_validation_summaries_counts"),
        ),
        sa.ForeignKeyConstraint(
            ["validation_run_id"],
            ["validation_runs.id"],
            name=op.f("fk_validation_summaries_validation_run_id_validation_runs"),
        ),
        sa.PrimaryKeyConstraint("validation_run_id", name=op.f("pk_validation_summaries")),
    )
    # Direct edits would invalidate historical validation provenance. Publish a new
    # version instead. Retention policy will require an explicit future design.
    op.execute("""
        CREATE FUNCTION dataguard_reject_contract_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Contract versions are immutable; publish a new version'
                USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER contract_versions_immutable
        BEFORE UPDATE OR DELETE ON contract_versions
        FOR EACH ROW EXECUTE FUNCTION dataguard_reject_contract_mutation()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER contract_versions_immutable ON contract_versions")
    op.execute("DROP FUNCTION dataguard_reject_contract_mutation()")
    op.drop_table("validation_summaries")
