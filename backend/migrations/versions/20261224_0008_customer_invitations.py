"""Customer enrollment and revocable invitations.

Revision ID: 20261224_0008
Revises: 20261224_0007
"""

import sqlalchemy as sa
from alembic import context, op

revision = "20261224_0008"
down_revision = "20261224_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_invitations",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("issuer_id", sa.Uuid(), nullable=True),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_account_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "username ~ '^[a-z0-9][a-z0-9._-]{2,63}$'",
            name=op.f("ck_workspace_invitations_username"),
        ),
        sa.CheckConstraint(
            "length(btrim(display_name)) > 0", name=op.f("ck_workspace_invitations_display_name")
        ),
        sa.CheckConstraint(
            "role IN ('admin','contributor','reviewer','viewer')",
            name=op.f("ck_workspace_invitations_role"),
        ),
        sa.CheckConstraint(
            "issuer_id IS NOT NULL OR role = 'admin'",
            name=op.f("ck_workspace_invitations_initial_admin"),
        ),
        sa.CheckConstraint(
            "token_digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_workspace_invitations_token_digest")
        ),
        sa.CheckConstraint("expires_at > created_at", name=op.f("ck_workspace_invitations_expiry")),
        sa.CheckConstraint(
            "(accepted_at IS NULL) = (accepted_account_id IS NULL)",
            name=op.f("ck_workspace_invitations_acceptance"),
        ),
        sa.CheckConstraint(
            "accepted_at IS NULL OR (revoked_at IS NULL AND accepted_at < expires_at)",
            name=op.f("ck_workspace_invitations_terminal_state"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_workspace_invitations_workspace_id_workspaces"),
        ),
        sa.ForeignKeyConstraint(
            ["issuer_id"], ["accounts.id"], name=op.f("fk_workspace_invitations_issuer_id_accounts")
        ),
        sa.ForeignKeyConstraint(
            ["accepted_account_id"],
            ["accounts.id"],
            name=op.f("fk_workspace_invitations_accepted_account_id_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_invitations")),
        sa.UniqueConstraint("token_digest", name=op.f("uq_workspace_invitations_token_digest")),
    )
    op.create_index(
        "ix_workspace_invitations_workspace_created",
        "workspace_invitations",
        ["workspace_id", "created_at", "id"],
    )


def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Invitation downgrade requires a live empty invitation table")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM workspace_invitations)")):
        raise RuntimeError("Cannot downgrade: customer invitation history exists")
    op.drop_index("ix_workspace_invitations_workspace_created", table_name="workspace_invitations")
    op.drop_table("workspace_invitations")
