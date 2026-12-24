"""Password hashing, revocable bearer sessions and trusted identity provisioning."""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import Connection, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert

from dataguard.ingestion.types import IngestionError
from dataguard.models import Account, AuthSession, Workspace, WorkspaceInvitation, WorkspaceMember
from dataguard.validation.service import audit

Role = Literal["admin", "contributor", "reviewer", "viewer"]
ROLES = ("admin", "contributor", "reviewer", "viewer")
ITERATIONS = 600_000
FAILURE_LIMIT = 5
FAILURE_WINDOW = timedelta(minutes=15)
MAX_SESSIONS = 10
DUMMY_HASH = f"pbkdf2_sha256${ITERATIONS}${'00' * 16}${'00' * 32}"


class AccessError(IngestionError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(code, message)
        self.status = status


def user_name(value: str) -> str:
    name = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", name):
        raise AccessError(422, "invalid_username", "Use 3–64 ASCII username characters")
    return name


def safe_name(value: str, *, maximum: int = 160) -> str:
    if not value or len(value) > maximum or value != value.strip() or not value.isprintable():
        raise AccessError(422, "invalid_name", "Provide a printable, trimmed name")
    return value


def password_bytes(password: str) -> bytes | None:
    if len(password) > 128 or "\x00" in password:
        return None
    try:
        return password.encode("utf-8")
    except UnicodeError:
        return None


def hash_password(password: str) -> str:
    raw = password_bytes(password)
    if raw is None or len(password) < 15:
        raise AccessError(422, "invalid_password", "Password must contain 15–128 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", raw, salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    raw = password_bytes(password)
    match = re.fullmatch(r"pbkdf2_sha256\$600000\$([0-9a-f]{32})\$([0-9a-f]{64})", encoded)
    # Always perform the bounded work factor even for invalid/unknown credentials.
    salt = bytes.fromhex(match[1]) if match else bytes(16)
    expected = bytes.fromhex(match[2]) if match else bytes(32)
    calculated = hashlib.pbkdf2_hmac("sha256", raw or b"invalid", salt, ITERATIONS)
    equal = secrets.compare_digest(calculated, expected)
    return bool(raw is not None and match is not None and equal)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def unauthorized() -> AccessError:
    return AccessError(401, "invalid_credentials", "Authentication required or credentials invalid")


def now(conn: Connection) -> datetime:
    return cast(datetime, conn.scalar(select(func.clock_timestamp())))


@dataclass(frozen=True)
class Principal:
    account_id: UUID
    username: str
    display_name: str
    session_id: UUID

    @property
    def actor(self) -> str:
        return f"user:{self.account_id}"


def create_account(
    conn: Connection, username: str, display_name: str, password: str
) -> dict[str, Any]:
    username = user_name(username)
    display_name = safe_name(display_name)
    password_hash = hash_password(password)
    ident = uuid4()
    result = conn.execute(
        upsert(Account)
        .values(id=ident, username=username, display_name=display_name, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[Account.username])
        .returning(Account.id)
    ).scalar_one_or_none()
    if result is None:
        raise AccessError(409, "account_exists", "Account already exists")
    return {
        "account_id": str(ident),
        "username": username,
        "display_name": display_name,
        "active": True,
    }


def lock_account(conn: Connection, ident: UUID, *, exclusive: bool) -> Any:
    row = (
        conn.execute(
            select(Account.__table__)
            .where(Account.id == ident)
            .with_for_update(read=not exclusive, of=Account, key_share=exclusive)
        )
        .mappings()
        .one_or_none()
    )
    return row


def _credential_check(conn: Connection, account: Any, password: str) -> bool:
    current = now(conn)
    attempts = account["failed_attempts"]
    started = account["failure_window_at"]
    if started is None or started + FAILURE_WINDOW <= current:
        attempts, started = 0, current
    valid = verify_password(password, account["password_hash"] if account["active"] else DUMMY_HASH)
    if attempts >= FAILURE_LIMIT or not account["active"]:
        return False
    if not valid:
        conn.execute(
            update(Account)
            .where(Account.id == account["id"])
            .values(failed_attempts=attempts + 1, failure_window_at=started)
        )
        return False
    conn.execute(
        update(Account)
        .where(Account.id == account["id"])
        .values(failed_attempts=0, failure_window_at=None)
    )
    return True


def login(
    conn: Connection, username: str, password: str, ttl_minutes: int
) -> dict[str, Any] | None:
    try:
        normalized = user_name(username)
    except AccessError:
        verify_password(password, DUMMY_HASH)
        return None
    account = (
        conn.execute(
            select(Account.__table__)
            .where(Account.username == normalized)
            .with_for_update(of=Account, key_share=True)
        )
        .mappings()
        .one_or_none()
    )
    if account is None:
        verify_password(password, DUMMY_HASH)
        return None
    if not _credential_check(conn, account, password):
        return None
    current = now(conn)
    ident = account["id"]
    # Account lock serializes issuance, revocation and password changes.
    conn.execute(
        delete(AuthSession).where(
            AuthSession.account_id == ident,
            (AuthSession.expires_at <= current) | AuthSession.revoked_at.is_not(None),
        )
    )
    excess = (
        select(AuthSession.id)
        .where(AuthSession.account_id == ident)
        .order_by(AuthSession.created_at.desc(), AuthSession.id.desc())
        .offset(MAX_SESSIONS - 1)
    )
    conn.execute(update(AuthSession).where(AuthSession.id.in_(excess)).values(revoked_at=current))
    token = secrets.token_urlsafe(32)
    expires = current + timedelta(minutes=ttl_minutes)
    conn.execute(
        insert(AuthSession).values(
            id=uuid4(), account_id=ident, token_digest=_digest(token), expires_at=expires
        )
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires.isoformat(),
        "account_id": str(ident),
        "username": account["username"],
    }


def authenticate(conn: Connection, token: str, *, exclusive: bool = False) -> Principal:
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise unauthorized()
    digest = _digest(token)
    account_id = conn.scalar(
        select(AuthSession.account_id).where(AuthSession.token_digest == digest)
    )
    if account_id is None:
        raise unauthorized()
    # Lock account first, then re-read session. Password changes and all logout
    # operations use the same exclusive account lock; in-flight reads finish first.
    account = lock_account(conn, account_id, exclusive=exclusive)
    if account is None or not account["active"]:
        raise unauthorized()
    session_id = conn.scalar(
        select(AuthSession.id).where(
            AuthSession.token_digest == digest,
            AuthSession.account_id == account_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > func.clock_timestamp(),
        )
    )
    if session_id is None:
        raise unauthorized()
    return Principal(account_id, account["username"], account["display_name"], session_id)


def revoke(conn: Connection, principal: Principal, *, all_sessions: bool) -> None:
    stmt = update(AuthSession).where(
        AuthSession.account_id == principal.account_id, AuthSession.revoked_at.is_(None)
    )
    if not all_sessions:
        stmt = stmt.where(AuthSession.id == principal.session_id)
    conn.execute(stmt.values(revoked_at=now(conn)))


def reset_password(conn: Connection, account_id: UUID, password: str) -> None:
    encoded = hash_password(password)
    if lock_account(conn, account_id, exclusive=True) is None:
        raise AccessError(404, "not_found", "Account not found")
    conn.execute(
        update(Account)
        .where(Account.id == account_id)
        .values(password_hash=encoded, failed_attempts=0, failure_window_at=None)
    )
    conn.execute(
        update(AuthSession)
        .where(AuthSession.account_id == account_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now(conn))
    )


def change_password(
    conn: Connection, principal: Principal, old_password: str, new_password: str
) -> bool:
    # The caller already holds the exclusive account lock.
    account = lock_account(conn, principal.account_id, exclusive=True)
    if account is None or not _credential_check(conn, account, old_password):
        return False
    reset_password(conn, principal.account_id, new_password)
    return True


def set_active(conn: Connection, account_id: UUID, active: bool) -> None:
    if lock_account(conn, account_id, exclusive=True) is None:
        raise AccessError(404, "not_found", "Account not found")
    conn.execute(
        update(Account)
        .where(Account.id == account_id)
        .values(active=active, failed_attempts=0, failure_window_at=None)
    )
    if not active:
        conn.execute(
            update(WorkspaceInvitation)
            .where(
                WorkspaceInvitation.issuer_id == account_id,
                WorkspaceInvitation.accepted_at.is_(None),
                WorkspaceInvitation.revoked_at.is_(None),
            )
            .values(revoked_at=now(conn))
        )
        conn.execute(
            update(AuthSession)
            .where(AuthSession.account_id == account_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now(conn))
        )


def lock_workspace(conn: Connection, workspace_id: UUID, *, exclusive: bool) -> None:
    if (
        conn.scalar(
            select(Workspace.id)
            .where(Workspace.id == workspace_id)
            .with_for_update(of=Workspace, read=not exclusive, key_share=exclusive)
        )
        is None
    ):
        raise AccessError(404, "not_found", "Resource not found")


def member_role(conn: Connection, workspace_id: UUID, account_id: UUID) -> Role | None:
    role = conn.scalar(
        select(WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.account_id == account_id
        )
    )
    return cast(Role, role) if role in ROLES else None


def set_member(
    conn: Connection,
    workspace_id: UUID,
    account_id: UUID,
    role: Role | None,
    *,
    actor: str = "local-cli",
) -> dict[str, Any]:
    # Serialize membership changes including the last-admin check. Scoped API
    # operations hold a shared workspace lock until their transaction commits.
    lock_workspace(conn, workspace_id, exclusive=True)
    existing = member_role(conn, workspace_id, account_id)
    if role is not None and role not in ROLES:
        raise AccessError(422, "invalid_role", "Unknown workspace role")
    if (
        role is not None
        and conn.scalar(
            select(Account.id).where(Account.id == account_id, Account.active.is_(True))
        )
        is None
    ):
        raise AccessError(404, "not_found", "Account not found or inactive")
    if role is None and existing is None:
        raise AccessError(404, "not_found", "Resource not found")
    if existing == "admin" and role != "admin":
        others = conn.scalar(
            select(func.count())
            .select_from(WorkspaceMember)
            .join(Account, Account.id == WorkspaceMember.account_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role == "admin",
                WorkspaceMember.account_id != account_id,
                Account.active.is_(True),
            )
        )
        if not others:
            raise AccessError(409, "last_admin", "Workspace must retain an active administrator")
    if existing != role:
        if existing == "admin" and role != "admin":
            conn.execute(
                update(WorkspaceInvitation)
                .where(
                    WorkspaceInvitation.workspace_id == workspace_id,
                    WorkspaceInvitation.issuer_id == account_id,
                    WorkspaceInvitation.accepted_at.is_(None),
                    WorkspaceInvitation.revoked_at.is_(None),
                )
                .values(revoked_at=now(conn))
            )
        if role is None:
            conn.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.account_id == account_id,
                )
            )
        else:
            conn.execute(
                upsert(WorkspaceMember)
                .values(workspace_id=workspace_id, account_id=account_id, role=role)
                .on_conflict_do_update(
                    index_elements=[WorkspaceMember.workspace_id, WorkspaceMember.account_id],
                    set_={"role": role},
                )
            )
        audit(
            conn,
            workspace_id,
            "membership_changed",
            "account",
            account_id,
            {"previous_role": existing, "role": role},
            actor=actor,
        )
    return {"workspace_id": str(workspace_id), "account_id": str(account_id), "role": role}


def bootstrap_workspace(
    conn: Connection, slug: str, name: str, admin_account_id: UUID
) -> dict[str, Any]:
    slug = safe_name(slug, maximum=100)
    name = safe_name(name)
    conn.execute(
        upsert(Workspace)
        .values(id=uuid4(), slug=slug, name=name)
        .on_conflict_do_nothing(index_elements=[Workspace.slug])
    )
    row = conn.execute(select(Workspace.id, Workspace.name).where(Workspace.slug == slug)).one()
    if row.name != name:
        raise AccessError(409, "name_conflict", "Workspace slug has a different name")
    set_member(conn, row.id, admin_account_id, "admin")
    return {"workspace_id": str(row.id), "slug": slug, "name": name}
