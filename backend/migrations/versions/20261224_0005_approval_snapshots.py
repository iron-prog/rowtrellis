"""Explicit review decisions, versioned snapshots and original row lineage.

Revision ID: 20261224_0005
Revises: 20261224_0004
"""

import sqlalchemy as sa
from alembic import op

revision = "20261224_0005"
down_revision = "20261224_0004"
branch_labels = None
depends_on = None

OLD_STATUS = "status IN ('received','validating','blocked','review','ready','accepted','failed')"
NEW_STATUS = (
    "status IN ('received','validating','blocked','review','ready','accepted','rejected','failed')"
)


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_validation_runs_submission_id_id", "validation_runs", ["submission_id", "id"]
    )
    op.add_column("submissions", sa.Column("latest_validation_run_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_submissions_latest_validation",
        "submissions",
        "validation_runs",
        ["id", "latest_validation_run_id"],
        ["submission_id", "id"],
    )
    # The old timestamps were not a reliable sequencing mechanism (transaction
    # timestamps can tie or precede lock acquisition). Only backfill unambiguous runs.
    op.execute("""
        UPDATE submissions s SET latest_validation_run_id = v.id
        FROM validation_runs v
        WHERE v.submission_id = s.id AND v.status = 'succeeded'
          AND NOT EXISTS (SELECT 1 FROM validation_runs other
                          WHERE other.submission_id = s.id AND other.id <> v.id)
    """)
    op.drop_constraint(op.f("ck_submissions_status"), "submissions", type_="check")
    op.create_check_constraint(op.f("ck_submissions_status"), "submissions", NEW_STATUS)
    op.create_unique_constraint(
        "uq_comparison_runs_result",
        "comparison_runs",
        ["id", "validation_run_id", "projection_outcome"],
    )

    op.add_column("approvals", sa.Column("submission_id", sa.Uuid()))
    op.add_column("approvals", sa.Column("comparison_id", sa.Uuid()))
    op.add_column("approvals", sa.Column("projection_outcome", sa.String(16)))
    op.add_column("approvals", sa.Column("warnings_acknowledged", sa.Boolean()))
    op.create_unique_constraint(op.f("uq_approvals_submission_id"), "approvals", ["submission_id"])
    op.create_unique_constraint(op.f("uq_approvals_comparison_id"), "approvals", ["comparison_id"])
    op.create_unique_constraint(
        "uq_approvals_comparison_decision",
        "approvals",
        ["validation_run_id", "comparison_id", "decision"],
    )
    op.create_foreign_key(
        "fk_approvals_submission_run",
        "approvals",
        "validation_runs",
        ["submission_id", "validation_run_id"],
        ["submission_id", "id"],
    )
    op.create_foreign_key(
        "fk_approvals_comparison_result",
        "approvals",
        "comparison_runs",
        ["comparison_id", "validation_run_id", "projection_outcome"],
        ["id", "validation_run_id", "projection_outcome"],
    )
    op.create_check_constraint(
        op.f("ck_approvals_workflow_decision"),
        "approvals",
        """
        (submission_id IS NULL AND comparison_id IS NULL AND projection_outcome IS NULL AND warnings_acknowledged IS NULL)
        OR (submission_id IS NOT NULL AND warnings_acknowledged IS NOT NULL AND length(btrim(actor)) > 0
            AND (note IS NULL OR length(note) BETWEEN 1 AND 2000)
            AND ((comparison_id IS NULL AND projection_outcome IS NULL)
                 OR (comparison_id IS NOT NULL AND projection_outcome IS NOT NULL))
            AND ((decision = 'rejected' AND note IS NOT NULL AND NOT warnings_acknowledged)
              OR (decision = 'approved' AND comparison_id IS NOT NULL AND projection_outcome IN ('pass','review')
                 AND ((run_outcome = 'review' OR projection_outcome = 'review') = warnings_acknowledged)
                 AND (NOT warnings_acknowledged OR note IS NOT NULL))))
    """,
    )

    op.add_column("snapshots", sa.Column("comparison_id", sa.Uuid()))
    op.add_column("snapshots", sa.Column("parent_snapshot_id", sa.Uuid()))
    op.add_column("snapshots", sa.Column("version", sa.Integer()))
    op.create_unique_constraint(op.f("uq_snapshots_comparison_id"), "snapshots", ["comparison_id"])
    op.create_unique_constraint(
        "uq_snapshots_dataset_version", "snapshots", ["dataset_id", "version"]
    )
    op.create_foreign_key(
        "fk_snapshots_comparison_approval",
        "snapshots",
        "approvals",
        ["validation_run_id", "comparison_id", "approval_decision"],
        ["validation_run_id", "comparison_id", "decision"],
    )
    op.create_foreign_key(
        "fk_snapshots_parent",
        "snapshots",
        "snapshots",
        ["dataset_id", "parent_snapshot_id"],
        ["dataset_id", "id"],
    )
    op.create_check_constraint(
        op.f("ck_snapshots_version_lineage"),
        "snapshots",
        """
        (comparison_id IS NULL AND parent_snapshot_id IS NULL AND version IS NULL)
        OR (comparison_id IS NOT NULL AND version IS NOT NULL
            AND ((version = 1 AND parent_snapshot_id IS NULL)
              OR (version > 1 AND parent_snapshot_id IS NOT NULL AND parent_snapshot_id <> id)))
    """,
    )

    op.add_column("snapshot_records", sa.Column("dataset_id", sa.Uuid()))
    op.add_column("snapshot_records", sa.Column("source_submission_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_snapshot_records_dataset_snapshot",
        "snapshot_records",
        "snapshots",
        ["dataset_id", "snapshot_id"],
        ["dataset_id", "id"],
    )
    op.create_foreign_key(
        "fk_snapshot_records_dataset_submission",
        "snapshot_records",
        "submissions",
        ["dataset_id", "source_submission_id"],
        ["dataset_id", "id"],
    )
    op.create_foreign_key(
        "fk_snapshot_records_source",
        "snapshot_records",
        "normalized_records",
        ["source_submission_id", "source_row"],
        ["submission_id", "source_row"],
    )
    op.create_check_constraint(
        op.f("ck_snapshot_records_source_lineage"),
        "snapshot_records",
        """
        (dataset_id IS NULL AND source_submission_id IS NULL)
        OR (dataset_id IS NOT NULL AND source_submission_id IS NOT NULL AND source_row > 1
            AND record_key ~ '^[0-9a-f]{64}$')
    """,
    )

    # Preserve legacy fixtures/history; Phase 5 evidence is append-only. The trusted
    # database administrator can still alter schema or truncate: not an auth boundary.
    op.execute("""
        CREATE FUNCTION dataguard_reject_decision_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Approval and accepted snapshot evidence is immutable' USING ERRCODE = '23514';
        END;
        $$
    """)
    for table, column in (
        ("approvals", "submission_id"),
        ("snapshots", "comparison_id"),
        ("snapshot_records", "source_submission_id"),
    ):
        op.execute(
            f"CREATE TRIGGER workflow_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW WHEN (OLD.{column} IS NOT NULL) EXECUTE FUNCTION dataguard_reject_decision_mutation()"
        )
    op.execute("""
        CREATE FUNCTION dataguard_check_snapshot_record() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE proposal uuid;
        BEGIN
            SELECT comparison_id INTO proposal FROM snapshots WHERE id = NEW.snapshot_id;
            IF proposal IS NOT NULL AND (NEW.source_submission_id IS NULL OR NOT EXISTS (
                SELECT 1 FROM comparison_records
                WHERE comparison_id = proposal AND record_key = NEW.record_key
                  AND source_row = NEW.source_row AND data = NEW.data
            )) THEN
                RAISE EXCEPTION 'Snapshot record must match the approved materialization' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute(
        "CREATE TRIGGER snapshot_record_match BEFORE INSERT OR UPDATE ON snapshot_records FOR EACH ROW EXECUTE FUNCTION dataguard_check_snapshot_record()"
    )
    op.execute("""
        CREATE FUNCTION dataguard_check_head_transition() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE candidate snapshots%ROWTYPE; prior snapshots%ROWTYPE; expected_rows bigint;
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                SELECT * INTO prior FROM snapshots WHERE id = OLD.snapshot_id;
            END IF;
            IF TG_OP = 'DELETE' THEN
                IF prior.comparison_id IS NOT NULL THEN
                    RAISE EXCEPTION 'Accepted head cannot be deleted' USING ERRCODE = '23514';
                END IF;
                RETURN OLD;
            END IF;
            SELECT * INTO candidate FROM snapshots WHERE id = NEW.snapshot_id;
            IF candidate.comparison_id IS NULL AND prior.comparison_id IS NULL THEN
                RETURN NEW; -- legacy head rows remain readable; service never writes them
            END IF;
            IF candidate.comparison_id IS NULL OR
               (TG_OP = 'UPDATE' AND (NEW.dataset_id <> OLD.dataset_id
                 OR prior.version IS NULL OR candidate.version <> prior.version + 1
                 OR candidate.parent_snapshot_id IS DISTINCT FROM OLD.snapshot_id))
               OR (TG_OP = 'INSERT' AND candidate.version <> 1)
               OR NOT EXISTS (
                   SELECT 1 FROM comparison_runs c WHERE c.id = candidate.comparison_id
                   AND c.head_snapshot_id IS NOT DISTINCT FROM candidate.parent_snapshot_id
                   AND c.baseline_snapshot_id IS NOT DISTINCT FROM candidate.parent_snapshot_id
                   AND c.baseline_kind IN ('initial', 'accepted')
               ) THEN
                RAISE EXCEPTION 'Accepted head must advance one linked version' USING ERRCODE = '23514';
            END IF;
            SELECT projected_count INTO expected_rows FROM comparison_runs WHERE id = candidate.comparison_id;
            IF (SELECT count(*) FROM snapshot_records WHERE snapshot_id = NEW.snapshot_id) <> expected_rows THEN
                RAISE EXCEPTION 'Snapshot materialization is incomplete' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute(
        "CREATE TRIGGER head_transition BEFORE INSERT OR UPDATE OR DELETE ON dataset_heads FOR EACH ROW EXECUTE FUNCTION dataguard_check_head_transition()"
    )


def downgrade() -> None:
    # Downgrading a live Phase 5 database would lose recorded decisions/provenance.
    # Refuse rather than silently stripping them. Disposable test DBs may be reset.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM approvals WHERE submission_id IS NOT NULL)
                OR EXISTS (SELECT 1 FROM snapshots WHERE comparison_id IS NOT NULL)
                OR EXISTS (SELECT 1 FROM submissions WHERE status = 'rejected')
            THEN RAISE EXCEPTION 'Phase 5 decisions exist; downgrade would lose review history';
            END IF;
        END; $$
    """)
    op.execute("DROP TRIGGER head_transition ON dataset_heads")
    op.execute("DROP FUNCTION dataguard_check_head_transition()")
    op.execute("DROP TRIGGER snapshot_record_match ON snapshot_records")
    op.execute("DROP FUNCTION dataguard_check_snapshot_record()")
    for table in ("approvals", "snapshots", "snapshot_records"):
        op.execute(f"DROP TRIGGER workflow_immutable ON {table}")
    op.execute("DROP FUNCTION dataguard_reject_decision_mutation()")
    for name in (
        "fk_snapshot_records_dataset_snapshot",
        "fk_snapshot_records_dataset_submission",
        "fk_snapshot_records_source",
        "ck_snapshot_records_source_lineage",
    ):
        op.drop_constraint(op.f(name), "snapshot_records")
    for col in ("dataset_id", "source_submission_id"):
        op.drop_column("snapshot_records", col)
    for name in (
        "fk_snapshots_comparison_approval",
        "fk_snapshots_parent",
        "uq_snapshots_comparison_id",
        "uq_snapshots_dataset_version",
        "ck_snapshots_version_lineage",
    ):
        op.drop_constraint(op.f(name), "snapshots")
    for col in ("comparison_id", "parent_snapshot_id", "version"):
        op.drop_column("snapshots", col)
    for name in (
        "fk_approvals_submission_run",
        "fk_approvals_comparison_result",
        "uq_approvals_submission_id",
        "uq_approvals_comparison_id",
        "uq_approvals_comparison_decision",
        "ck_approvals_workflow_decision",
    ):
        op.drop_constraint(op.f(name), "approvals")
    for col in ("submission_id", "comparison_id", "projection_outcome", "warnings_acknowledged"):
        op.drop_column("approvals", col)
    op.drop_constraint("uq_comparison_runs_result", "comparison_runs")
    op.drop_constraint(op.f("ck_submissions_status"), "submissions", type_="check")
    op.create_check_constraint(op.f("ck_submissions_status"), "submissions", OLD_STATUS)
    op.drop_constraint("fk_submissions_latest_validation", "submissions")
    op.drop_column("submissions", "latest_validation_run_id")
    op.drop_constraint("uq_validation_runs_submission_id_id", "validation_runs")
