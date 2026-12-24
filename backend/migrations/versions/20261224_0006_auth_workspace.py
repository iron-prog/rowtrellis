"""Installation identities, scoped memberships and opaque sessions.

Revision ID: 20261224_0006
Revises: 20261224_0005
"""

import sqlalchemy as sa
from alembic import op

revision = "20261224_0006"
down_revision = "20261224_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("password_hash", sa.String(160), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_window_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("username", name=op.f("uq_accounts_username")),
        sa.CheckConstraint(
            "username ~ '^[a-z0-9][a-z0-9._-]{2,63}$'", name=op.f("ck_accounts_username")
        ),
        sa.CheckConstraint(
            "length(btrim(display_name)) > 0", name=op.f("ck_accounts_display_name")
        ),
        sa.CheckConstraint(
            "failed_attempts BETWEEN 0 AND 5", name=op.f("ck_accounts_failed_attempts")
        ),
        sa.CheckConstraint(
            "(failed_attempts = 0 AND failure_window_at IS NULL) OR (failed_attempts > 0 AND failure_window_at IS NOT NULL)",
            name=op.f("ck_accounts_failure_window"),
        ),
    )
    op.create_table(
        "workspace_members",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id"), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.CheckConstraint(
            "role IN ('admin','contributor','reviewer','viewer')",
            name=op.f("ck_workspace_members_role"),
        ),
    )
    op.create_index(
        "ix_workspace_members_account", "workspace_members", ["account_id", "workspace_id"]
    )
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "token_digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_auth_sessions_token_digest")
        ),
        sa.CheckConstraint("expires_at > created_at", name=op.f("ck_auth_sessions_expiry")),
    )
    op.create_index(
        "ix_auth_sessions_account_expiry", "auth_sessions", ["account_id", "expires_at"]
    )
    op.create_index(
        "ix_comparison_runs_validation_created",
        "comparison_runs",
        ["validation_run_id", "created_at", "id"],
    )


def downgrade() -> None:
    # Never silently drop operator identities and membership policy.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM accounts) THEN
                RAISE EXCEPTION 'Phase 6 accounts exist; downgrade would lose authentication policy';
            END IF;
        END; $$
    """)
    op.drop_index("ix_comparison_runs_validation_created", table_name="comparison_runs")
    op.drop_table("auth_sessions")
    op.drop_table("workspace_members")
    op.drop_table("accounts")
