"""Operator-created customer workspaces and scoped single-use enrollment.

Credentials never leave the issuing response except by explicit handoff.
Workspace locking orders issuance, acceptance, revocation and membership edits.
"""

import hashlib
import re
import secrets
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, case, func, select, update
from sqlalchemy.dialects.postgresql import insert

from dataguard.auth.service import (
    ROLES,
    AccessError,
    Role,
    create_account,
    lock_workspace,
    member_role,
    now,
    safe_name,
    set_member,
    user_name,
)
from dataguard.models import Account, Workspace, WorkspaceMember
from dataguard.models import WorkspaceInvitation as Invite
from dataguard.validation.service import audit

MAX_PENDING = 50
MAX_TTL_HOURS = 168


def _unavailable() -> AccessError:
    return AccessError(
        409,
        "invitation_unavailable",
        "Invitation unavailable; ask your administrator for a new one",
    )


def _pending() -> Any:
    return (
        Invite.revoked_at.is_(None)
        & Invite.accepted_at.is_(None)
        & (Invite.expires_at > func.clock_timestamp())
    )


def _active_admin(conn: Connection, workspace: UUID, account: UUID) -> bool:
    return member_role(conn, workspace, account) == "admin" and bool(
        conn.scalar(select(Account.active).where(Account.id == account))
    )


def issue(
    conn: Connection,
    workspace: UUID,
    username: str,
    display_name: str,
    role: Role,
    hours: int,
    *,
    issuer: UUID | None,
) -> dict[str, Any]:
    username, display_name = user_name(username), safe_name(display_name)
    if role not in ROLES or not 1 <= hours <= MAX_TTL_HOURS:
        raise AccessError(
            422, "invalid_invitation", "Specify a workspace role and expiry of 1–168 hours"
        )
    lock_workspace(conn, workspace, exclusive=True)
    if issuer is None:
        # The trusted operator may enroll the initial admin, never silently
        # create another admin in an occupied customer workspace.
        if (
            role != "admin"
            or conn.scalar(
                select(WorkspaceMember.account_id)
                .where(WorkspaceMember.workspace_id == workspace)
                .limit(1)
            )
            is not None
        ):
            raise AccessError(
                409, "workspace_occupied", "Initial enrollment requires an empty workspace"
            )
    elif not _active_admin(conn, workspace, issuer):
        raise AccessError(403, "forbidden", "Workspace administrator required")
    if conn.scalar(select(Account.id).where(Account.username == username)) is not None:
        raise AccessError(
            409, "username_unavailable", "Choose a new username or grant an existing account access"
        )
    if (
        conn.scalar(
            select(Invite.id)
            .where(Invite.workspace_id == workspace, Invite.username == username, _pending())
            .limit(1)
        )
        is not None
    ):
        raise AccessError(
            409,
            "invitation_exists",
            "Revoke the previous pending invitation before issuing another",
        )
    if (
        conn.scalar(
            select(func.count())
            .select_from(Invite)
            .where(Invite.workspace_id == workspace, _pending())
        )
        or 0
    ) >= MAX_PENDING:
        raise AccessError(
            409, "invitation_capacity", "Too many pending invitations; revoke unused invitations"
        )
    ident, secret = uuid4(), secrets.token_urlsafe(32)
    expires = now(conn) + timedelta(hours=hours)
    conn.execute(
        insert(Invite).values(
            id=ident,
            workspace_id=workspace,
            username=username,
            display_name=display_name,
            role=role,
            issuer_id=issuer,
            token_digest=hashlib.sha256(secret.encode("ascii")).hexdigest(),
            expires_at=expires,
        )
    )
    audit(
        conn,
        workspace,
        "invitation_issued",
        "invitation",
        ident,
        {"role": role},
        actor=f"user:{issuer}" if issuer else "local-cli",
    )
    return {
        "invitation_id": str(ident),
        "workspace_id": str(workspace),
        "username": username,
        "role": role,
        "expires_at": expires.isoformat(),
        "activation_code": secret,
    }


def provision_customer(
    conn: Connection, slug: str, name: str, username: str, display_name: str, hours: int
) -> dict[str, Any]:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,99}", slug):
        raise AccessError(
            422, "invalid_slug", "Use lowercase letters, numbers, hyphens or underscores"
        )
    name = safe_name(name)
    workspace = conn.execute(
        insert(Workspace)
        .values(id=uuid4(), slug=slug, name=name)
        .on_conflict_do_nothing(index_elements=[Workspace.slug])
        .returning(Workspace.id)
    ).scalar_one_or_none()
    if workspace is None:
        raise AccessError(409, "workspace_exists", "Workspace already exists; no changes made")
    audit(conn, workspace, "customer_workspace_created", "workspace", workspace, {})
    return {
        "name": name,
        "slug": slug,
        **issue(conn, workspace, username, display_name, "admin", hours, issuer=None),
    }


def reissue_initial(
    conn: Connection,
    workspace: UUID,
    username: str,
    display_name: str,
    hours: int,
) -> dict[str, Any]:
    lock_workspace(conn, workspace, exclusive=True)
    # All old operator tokens for this empty workspace are invalidated in the
    # same transaction. Any later error rolls the revocations back.
    conn.execute(
        update(Invite)
        .where(Invite.workspace_id == workspace, Invite.issuer_id.is_(None), _pending())
        .values(revoked_at=now(conn))
    )
    return issue(conn, workspace, username, display_name, "admin", hours, issuer=None)


def invitation_columns(workspace: UUID) -> Any:
    # Never select token_digest. Calculated status uses database time.
    return (
        select(
            Invite.id.label("invitation_id"),
            Invite.username,
            Invite.display_name,
            Invite.role,
            Invite.created_at,
            Invite.expires_at,
            case(
                (Invite.accepted_at.is_not(None), "accepted"),
                (Invite.revoked_at.is_not(None), "revoked"),
                (Invite.expires_at <= func.clock_timestamp(), "expired"),
                else_="pending",
            ).label("status"),
        )
        .where(Invite.workspace_id == workspace)
        .order_by(Invite.created_at.desc(), Invite.id.desc())
    )


def revoke_invitation(
    conn: Connection, workspace: UUID, ident: UUID, actor: str, *, initial_only: bool = False
) -> None:
    lock_workspace(conn, workspace, exclusive=True)
    statement = update(Invite).where(
        Invite.workspace_id == workspace, Invite.id == ident, _pending()
    )
    if initial_only:
        statement = statement.where(Invite.issuer_id.is_(None))
    result = conn.execute(
        statement.values(revoked_at=now(conn)).returning(Invite.id)
    ).scalar_one_or_none()
    if result is None:
        raise AccessError(404, "not_found", "Pending invitation not found")
    audit(conn, workspace, "invitation_revoked", "invitation", ident, {}, actor=actor)


def activate(conn: Connection, code: str, password: str) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
        raise _unavailable()
    digest = hashlib.sha256(code.encode("ascii")).hexdigest()
    workspace = conn.scalar(
        select(Invite.workspace_id).where(Invite.token_digest == digest, _pending())
    )
    if workspace is None:
        raise _unavailable()
    lock_workspace(conn, workspace, exclusive=True)
    item = (
        conn.execute(
            select(Invite.__table__)
            .where(Invite.token_digest == digest, _pending())
            .with_for_update(of=Invite)
        )
        .mappings()
        .one_or_none()
    )
    if item is None:
        raise _unavailable()
    issuer = item["issuer_id"]
    if issuer is None:
        if (
            conn.scalar(
                select(WorkspaceMember.account_id)
                .where(WorkspaceMember.workspace_id == workspace)
                .limit(1)
            )
            is not None
        ):
            raise _unavailable()
    elif not _active_admin(conn, workspace, issuer):
        raise _unavailable()
    try:
        account = create_account(conn, item["username"], item["display_name"], password)
    except AccessError as exc:
        if exc.code == "account_exists":
            raise _unavailable() from None
        raise
    accepted = now(conn)
    if accepted >= item["expires_at"]:
        raise _unavailable()  # Roll back new account if expiry raced hashing.
    account_id = UUID(account["account_id"])
    set_member(conn, workspace, account_id, item["role"], actor=f"user:{account_id}")
    conn.execute(
        update(Invite)
        .where(Invite.id == item["id"])
        .values(
            accepted_at=accepted,
            accepted_account_id=account_id,
        )
    )
    audit(
        conn,
        workspace,
        "invitation_accepted",
        "invitation",
        item["id"],
        {"role": item["role"]},
        actor=f"user:{account_id}",
    )
    return {"username": account["username"], "workspace_id": str(workspace)}
