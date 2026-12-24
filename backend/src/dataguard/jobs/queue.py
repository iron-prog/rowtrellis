"""Queue admission, leases, recovery, cancellation and scoped metadata.

A claim is durable before execution. The worker holds the job row lock for the
entire business transaction; an expired lease can only be recovered when that
lock is free. Domain changes and the success receipt commit together.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, func, insert, select, text, update
from sqlalchemy.sql import Select

from dataguard.auth.service import (
    AccessError,
    Principal,
    lock_account,
    lock_workspace,
    member_role,
    now,
)
from dataguard.config import Settings
from dataguard.http.scope import PERMISSION, Permission, Scope, not_found
from dataguard.jobs.types import (
    ApproveTask,
    CompareTask,
    IngestTask,
    ProcessTask,
    StoredTask,
    ValidateTask,
)
from dataguard.models import Dataset, ProcessingJob, ProcessingNode
from dataguard.validation.service import audit

ACTIVE = ("queued", "running")
TERMINAL = ("succeeded", "failed", "cancelled")
# Dedicated transaction advisory lock for bounded admission (not execution).
ADMISSION_LOCK = 819_246_081
NODE_STALE_SECONDS = 30


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    token: UUID


def permission_for(task: StoredTask) -> Permission:
    return "review" if isinstance(task, ApproveTask) else "write"


def actor_scope(
    conn: Connection, workspace_id: UUID, owner_id: UUID, permission: Permission
) -> Scope:
    """Authorize durable intent using live account/membership, not a saved token."""
    account = lock_account(conn, owner_id, exclusive=False)
    if account is None or not account["active"]:
        raise AccessError(403, "job_authorization_revoked", "Job owner's account is inactive")
    if member_role(conn, workspace_id, owner_id) is None:
        raise AccessError(403, "job_authorization_revoked", "Job owner lost workspace access")
    lock_workspace(conn, workspace_id, exclusive=False)
    role = member_role(conn, workspace_id, owner_id)
    if role is None or role not in PERMISSION[permission]:
        raise AccessError(403, "job_authorization_revoked", "Job owner lost permission")
    # Session credentials are intentionally never stored. Only actor identity is used.
    principal = Principal(owner_id, account["username"], account["display_name"], UUID(int=0))
    return Scope(conn, principal, workspace_id, role)


def resolve_task(scope: Scope, task: StoredTask) -> UUID:
    if scope.role not in PERMISSION[permission_for(task)]:
        raise AccessError(403, "forbidden", "Workspace role does not permit this job")
    if isinstance(task, IngestTask):
        return scope.require("dataset", task.dataset_id)
    if isinstance(task, (ValidateTask, ProcessTask)):
        dataset = scope.require("submission", task.submission_id)
        scope.require("contract", task.contract_id, dataset_id=dataset)
        return dataset
    if isinstance(task, CompareTask):
        dataset = scope.require("validation", task.run_id)
        if task.snapshot_id:
            scope.require("snapshot", task.snapshot_id, dataset_id=dataset)
        if task.reference_id:
            scope.require("comparison", task.reference_id, dataset_id=dataset)
        return dataset
    return scope.require("comparison", task.comparison_id)


def request_digest(task: StoredTask, run_at: datetime | None) -> str:
    body = {
        "task": task.model_dump(mode="json"),
        "run_at": run_at.astimezone(UTC).isoformat() if run_at else None,
    }
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def job_columns() -> Select[Any]:
    # Never serialize job payloads, lease credentials or queued file bytes.
    return select(
        ProcessingJob.id.label("job_id"),
        ProcessingJob.dataset_id,
        Dataset.name.label("dataset_name"),
        ProcessingJob.owner_id,
        ProcessingJob.request_id,
        ProcessingJob.kind,
        ProcessingJob.schedule_id,
        ProcessingJob.target_submission_id,
        ProcessingJob.status,
        ProcessingJob.available_at,
        ProcessingJob.attempts,
        ProcessingJob.max_attempts,
        ProcessingJob.created_at,
        ProcessingJob.started_at,
        ProcessingJob.finished_at,
        ProcessingJob.result,
        ProcessingJob.error_code,
    ).join(Dataset, Dataset.id == ProcessingJob.dataset_id)


def get_job(conn: Connection, workspace_id: UUID, job_id: UUID) -> dict[str, Any]:
    row = (
        conn.execute(
            job_columns().where(
                ProcessingJob.workspace_id == workspace_id, ProcessingJob.id == job_id
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise not_found()
    return dict(row)


def admission_lock(conn: Connection) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": ADMISSION_LOCK})


def enqueue(
    scope: Scope,
    settings: Settings,
    task: StoredTask,
    request_id: UUID,
    *,
    run_at: datetime | None = None,
    upload_bytes: bytes | None = None,
    schedule_id: UUID | None = None,
) -> dict[str, Any]:
    conn, workspace = scope.conn, scope.workspace_id
    dataset_id = resolve_task(scope, task)
    if isinstance(task, IngestTask):
        if (
            upload_bytes is None
            or not 0 < len(upload_bytes) <= 10 * 1024 * 1024
            or hashlib.sha256(upload_bytes).hexdigest() != task.file_sha256
        ):
            raise AccessError(422, "invalid_job_file", "Queued file does not match its digest")
    elif upload_bytes is not None:
        raise AccessError(422, "invalid_job_file", "Unexpected queued file data")
    if isinstance(task, ApproveTask) and run_at is not None:
        raise AccessError(422, "scheduled_approval", "Approvals cannot be scheduled")
    digest = request_digest(task, run_at)
    admission_lock(conn)
    existing = conn.execute(
        select(ProcessingJob.id, ProcessingJob.owner_id, ProcessingJob.request_sha256).where(
            ProcessingJob.workspace_id == workspace, ProcessingJob.request_id == request_id
        )
    ).one_or_none()
    if existing:
        if existing.owner_id != scope.principal.account_id or existing.request_sha256 != digest:
            raise AccessError(409, "idempotency_conflict", "Request ID was already used")
        return get_job(conn, workspace, existing.id)
    instant = now(conn)
    if run_at is not None and run_at > instant + timedelta(days=30):
        raise AccessError(422, "schedule_range", "Jobs may be scheduled up to 30 days ahead")
    total, local = conn.execute(
        select(
            func.count(),
            func.count().filter(ProcessingJob.workspace_id == workspace),
        ).where(ProcessingJob.status.in_(ACTIVE))
    ).one()
    if total >= settings.job_max_pending_global or local >= settings.job_max_pending_workspace:
        raise AccessError(429, "queue_capacity", "Processing queue is at capacity; retry later")
    lifetime = conn.scalar(
        select(func.count())
        .select_from(ProcessingJob)
        .where(ProcessingJob.workspace_id == workspace)
    )
    if lifetime is not None and lifetime >= settings.workspace_max_jobs:
        raise AccessError(
            429, "queue_capacity", "Workspace job history limit reached; contact the operator"
        )
    ident = uuid4()
    conn.execute(
        insert(ProcessingJob).values(
            id=ident,
            workspace_id=workspace,
            dataset_id=dataset_id,
            owner_id=scope.principal.account_id,
            request_id=request_id,
            request_sha256=digest,
            kind=task.kind,
            payload=task.model_dump(mode="json"),
            upload_bytes=upload_bytes,
            schedule_id=schedule_id,
            target_submission_id=task.submission_id
            if isinstance(task, (ValidateTask, ProcessTask))
            else None,
            target_contract_id=task.contract_id
            if isinstance(task, (ValidateTask, ProcessTask))
            else None,
            status="queued",
            available_at=max(instant, run_at or instant),
            max_attempts=settings.job_max_attempts,
        )
    )
    audit(
        conn,
        workspace,
        "job_queued",
        "processing_job",
        ident,
        {"kind": task.kind, "dataset_id": str(dataset_id)},
        actor=scope.principal.actor,
    )
    return get_job(conn, workspace, ident)


def terminal_values(
    status: str,
    instant: datetime,
    *,
    result: dict[str, Any] | None = None,
    error_code: str | None = None,
) -> dict[str, Any]:
    return dict(
        status=status,
        finished_at=instant,
        result=result,
        error_code=error_code,
        lease_token=None,
        lease_until=None,
        payload={},
        upload_bytes=None,
    )


def cancel(scope: Scope, job_id: UUID) -> dict[str, Any]:
    conn = scope.conn
    # Read for visibility then use a nonblocking lock, so cancellation never
    # waits behind an in-flight domain transaction or reverses its lock order.
    visible = get_job(conn, scope.workspace_id, job_id)
    allowed = scope.role == "admin" or (
        visible["owner_id"] == scope.principal.account_id
        and scope.role in PERMISSION["review" if visible["kind"] == "approve" else "write"]
    )
    if not allowed:
        raise AccessError(403, "forbidden", "Only the job owner or an administrator may cancel")
    row = conn.execute(
        select(ProcessingJob.status)
        .where(ProcessingJob.id == job_id, ProcessingJob.workspace_id == scope.workspace_id)
        .with_for_update(skip_locked=True)
    ).one_or_none()
    if row is None or row.status not in ("queued", "cancelled"):
        raise AccessError(409, "job_not_cancellable", "Only queued jobs can be cancelled")
    if row.status == "queued":
        conn.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == job_id)
            .values(**terminal_values("cancelled", now(conn), error_code="cancelled_by_user"))
        )
        audit(
            conn,
            scope.workspace_id,
            "job_cancelled",
            "processing_job",
            job_id,
            {},
            actor=scope.principal.actor,
        )
    return get_job(conn, scope.workspace_id, job_id)


def retry_delay(attempts: int) -> timedelta:
    return timedelta(seconds=min(300, 2 ** min(8, max(1, attempts))))


def fail_locked(conn: Connection, row: Any, code: str, *, retryable: bool) -> str:
    instant = now(conn)
    if retryable and row.attempts < row.max_attempts:
        status = "queued"
        values: dict[str, Any] = dict(
            status=status,
            available_at=instant + retry_delay(row.attempts),
            lease_token=None,
            lease_until=None,
            error_code=code,
        )
        action = "job_retry_scheduled"
    else:
        status = "failed"
        values = terminal_values(status, instant, error_code=code)
        action = "job_failed"
    conn.execute(update(ProcessingJob).where(ProcessingJob.id == row.id).values(**values))
    audit(
        conn,
        row.workspace_id,
        action,
        "processing_job",
        row.id,
        {"attempts": row.attempts, "error_code": code},
        actor=f"user:{row.owner_id}",
    )
    return status


def recover_expired(conn: Connection, limit: int = 20) -> int:
    rows = conn.execute(
        select(
            ProcessingJob.id,
            ProcessingJob.workspace_id,
            ProcessingJob.owner_id,
            ProcessingJob.attempts,
            ProcessingJob.max_attempts,
        )
        .where(
            ProcessingJob.status == "running", ProcessingJob.lease_until <= func.clock_timestamp()
        )
        .order_by(ProcessingJob.lease_until, ProcessingJob.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    for row in rows:
        fail_locked(conn, row, "worker_lease_expired", retryable=True)
    return len(rows)


def claim_next(conn: Connection, settings: Settings) -> Claim | None:
    row = conn.execute(
        select(ProcessingJob.id)
        .where(
            ProcessingJob.status == "queued",
            ProcessingJob.attempts < ProcessingJob.max_attempts,
            ProcessingJob.available_at <= func.clock_timestamp(),
        )
        .order_by(ProcessingJob.available_at, ProcessingJob.created_at, ProcessingJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).one_or_none()
    if row is None:
        return None
    instant, token = now(conn), uuid4()
    conn.execute(
        update(ProcessingJob)
        .where(ProcessingJob.id == row.id)
        .values(
            status="running",
            attempts=ProcessingJob.attempts + 1,
            lease_token=token,
            lease_until=instant + timedelta(seconds=settings.job_lease_seconds),
            started_at=func.coalesce(ProcessingJob.started_at, instant),
            error_code=None,
        )
    )
    return Claim(row.id, token)


def node_counts(conn: Connection) -> dict[str, int]:
    rows = conn.execute(
        select(ProcessingNode.kind, func.count())
        .where(ProcessingNode.last_seen_at >= now(conn) - timedelta(seconds=NODE_STALE_SECONDS))
        .group_by(ProcessingNode.kind)
    ).all()
    return {"worker": 0, "scheduler": 0} | {str(kind): int(count) for kind, count in rows}


def summary(conn: Connection, workspace_id: UUID) -> dict[str, Any]:
    counts = dict(
        conn.execute(
            select(ProcessingJob.status, func.count())
            .where(ProcessingJob.workspace_id == workspace_id)
            .group_by(ProcessingJob.status)
        )
        .tuples()
        .all()
    )
    oldest = conn.scalar(
        select(func.min(ProcessingJob.available_at)).where(
            ProcessingJob.workspace_id == workspace_id,
            ProcessingJob.status == "queued",
            ProcessingJob.available_at <= func.clock_timestamp(),
        )
    )
    return {"counts": counts, "oldest_due_at": oldest, "nodes": node_counts(conn)}
