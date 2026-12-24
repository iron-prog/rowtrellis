"""Durable recurring dataset schedules with coalesced missed intervals."""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4, uuid5

from sqlalchemy import Connection, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.sql import Select

from dataguard.auth.service import AccessError, now
from dataguard.config import Settings
from dataguard.http.scope import Scope
from dataguard.jobs.queue import ACTIVE, actor_scope, admission_lock, enqueue
from dataguard.jobs.types import ProcessTask, ScheduleRequest
from dataguard.models import ContractVersion, Dataset, JobSchedule, ProcessingJob, Submission
from dataguard.validation.service import audit


def schedule_columns() -> Select[Any]:
    return select(
        JobSchedule.id.label("schedule_id"),
        JobSchedule.dataset_id,
        Dataset.name.label("dataset_name"),
        JobSchedule.owner_id,
        JobSchedule.interval_minutes,
        JobSchedule.enabled,
        JobSchedule.next_run_at,
        JobSchedule.last_dispatch_at,
        JobSchedule.last_status,
        JobSchedule.created_at,
    ).join(Dataset, Dataset.id == JobSchedule.dataset_id)


def save_schedule(scope: Scope, dataset_id: UUID, body: ScheduleRequest) -> dict[str, Any]:
    scope.require("dataset", dataset_id)
    if scope.role != "admin":
        raise AccessError(403, "forbidden", "Only an administrator can configure a schedule")
    conn, instant = scope.conn, now(scope.conn)
    if body.first_run_at and body.first_run_at > instant + timedelta(days=30):
        raise AccessError(422, "schedule_range", "First run may be at most 30 days ahead")
    # Serialize new schedule admission as well; at most 100 schedules/workspace.
    admission_lock(conn)
    current = conn.execute(
        select(JobSchedule.id).where(
            JobSchedule.workspace_id == scope.workspace_id, JobSchedule.dataset_id == dataset_id
        )
    ).scalar_one_or_none()
    if current is None:
        count = conn.scalar(
            select(func.count())
            .select_from(JobSchedule)
            .where(JobSchedule.workspace_id == scope.workspace_id)
        )
        if count is not None and count >= 100:
            raise AccessError(429, "schedule_capacity", "Workspace schedule limit reached")
    values = dict(
        owner_id=scope.principal.account_id,
        enabled=body.enabled,
        interval_minutes=body.interval_minutes,
        next_run_at=max(instant, body.first_run_at or instant),
    )
    stmt = (
        insert(JobSchedule)
        .values(id=uuid4(), workspace_id=scope.workspace_id, dataset_id=dataset_id, **values)
        .on_conflict_do_update(
            index_elements=[JobSchedule.workspace_id, JobSchedule.dataset_id], set_=values
        )
        .returning(JobSchedule.id)
    )
    ident = conn.execute(stmt).scalar_one()
    audit(
        conn,
        scope.workspace_id,
        "schedule_configured",
        "job_schedule",
        ident,
        {
            "enabled": body.enabled,
            "interval_minutes": body.interval_minutes,
            "dataset_id": str(dataset_id),
        },
        actor=scope.principal.actor,
    )
    return dict(conn.execute(schedule_columns().where(JobSchedule.id == ident)).mappings().one())


def next_occurrence(due: datetime, instant: datetime, interval_minutes: int) -> datetime:
    period = timedelta(minutes=interval_minutes)
    # Fixed cadence, coalesce arbitrarily many missed ticks without a catch-up flood.
    return due + period * (max(0, (instant - due) // period) + 1)


def dispatch_due(conn: Connection, settings: Settings) -> bool:
    # Read the candidate without locking, authorize owner/workspace first,
    # then take admission and row locks in the same order as configuration.
    candidate = conn.execute(
        select(JobSchedule.id, JobSchedule.workspace_id, JobSchedule.owner_id)
        .where(JobSchedule.enabled.is_(True), JobSchedule.next_run_at <= func.clock_timestamp())
        .order_by(JobSchedule.next_run_at, JobSchedule.id)
        .limit(1)
    ).one_or_none()
    if candidate is None:
        return False
    try:
        scope: Scope | None = actor_scope(
            conn, candidate.workspace_id, candidate.owner_id, "manage"
        )
    except AccessError as exc:
        if exc.status not in (403, 404):
            raise
        scope = None
    admission_lock(conn)
    schedule = (
        conn.execute(
            select(JobSchedule.__table__)
            .where(
                JobSchedule.id == candidate.id,
                JobSchedule.owner_id == candidate.owner_id,
                JobSchedule.enabled.is_(True),
                JobSchedule.next_run_at <= func.clock_timestamp(),
            )
            .with_for_update(skip_locked=True)
        )
        .mappings()
        .one_or_none()
    )
    if schedule is None:
        return False
    instant = now(conn)
    enabled = True
    status = "no_pending"
    try:
        with conn.begin_nested():
            if scope is None:
                raise AccessError(403, "job_authorization_revoked", "Schedule owner lost access")
            scope.require("dataset", schedule.dataset_id)
            busy = conn.scalar(
                select(ProcessingJob.id)
                .where(ProcessingJob.schedule_id == schedule.id, ProcessingJob.status.in_(ACTIVE))
                .limit(1)
            )
            if busy is not None:
                status = "busy"
            else:
                # Process at most one oldest received feed per interval, with the
                # newest contract at dispatch. Failed validation is visible and
                # requires an explicit operator action, not an endless retry loop.
                contract = conn.scalar(
                    select(ContractVersion.id)
                    .where(ContractVersion.dataset_id == schedule.dataset_id)
                    .order_by(ContractVersion.version.desc())
                    .limit(1)
                )
                # A prior failed/cancelled occurrence is not silently repeated
                # for the same immutable submission and contract version.
                already_dispatched = (
                    select(ProcessingJob.id)
                    .where(
                        ProcessingJob.schedule_id == schedule.id,
                        ProcessingJob.target_submission_id == Submission.id,
                        ProcessingJob.target_contract_id == contract,
                    )
                    .exists()
                )
                submission = conn.scalar(
                    select(Submission.id)
                    .where(
                        Submission.dataset_id == schedule.dataset_id,
                        Submission.status == "received",
                        ~already_dispatched,
                    )
                    .order_by(Submission.created_at, Submission.id)
                    .limit(1)
                )
                if submission is not None and contract is None:
                    status = "no_contract"
                elif submission is not None and contract is not None:
                    enqueue(
                        scope,
                        settings,
                        ProcessTask(kind="process", submission_id=submission, contract_id=contract),
                        uuid5(schedule.id, schedule.next_run_at.isoformat()),
                        schedule_id=schedule.id,
                    )
                    status = "queued"
    except AccessError as exc:
        if exc.code == "queue_capacity":
            status = "capacity"
        elif exc.status in (403, 404):
            status, enabled = "owner_revoked", False
        else:
            raise
    conn.execute(
        update(JobSchedule)
        .where(JobSchedule.id == schedule.id)
        .values(
            next_run_at=next_occurrence(schedule.next_run_at, instant, schedule.interval_minutes),
            last_dispatch_at=instant,
            last_status=status,
            enabled=enabled,
        )
    )
    return True
