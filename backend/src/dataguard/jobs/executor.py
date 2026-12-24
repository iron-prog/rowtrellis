"""Fenced, transactional job execution using the existing business services."""

import hashlib
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, func, select, text, update
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError, TimeoutError

from dataguard.approval.service import decide
from dataguard.auth.service import now
from dataguard.comparison.service import create_comparison
from dataguard.config import Settings
from dataguard.ingestion.service import ingest_bytes
from dataguard.ingestion.types import IngestionError
from dataguard.jobs.queue import (
    Claim,
    actor_scope,
    fail_locked,
    permission_for,
    resolve_task,
    terminal_values,
)
from dataguard.jobs.types import ApproveTask, CompareTask, IngestTask, ProcessTask, stored_task
from dataguard.models import ComparisonRun, ProcessingJob, Submission, ValidationRun
from dataguard.operations.quota import reserve_source, workspace_write
from dataguard.validation.service import audit, validate_submission


def limits(conn: Connection, settings: Settings) -> None:
    # Transaction-local so pooled connections never leak timeouts into other callers.
    conn.execute(
        text("SELECT set_config('lock_timeout', :value, true)"),
        {"value": f"{settings.job_lock_timeout_seconds}s"},
    )
    conn.execute(
        text("SELECT set_config('statement_timeout', :value, true)"),
        {"value": f"{settings.job_statement_timeout_seconds}s"},
    )


def run_task(conn: Connection, row: Any, settings: Settings) -> dict[str, Any]:
    try:
        task = stored_task.validate_python(row.payload)
    except ValidationError:
        raise IngestionError("invalid_job", "Stored job payload is invalid") from None
    if row.kind != task.kind:
        raise IngestionError("invalid_job", "Stored job kind does not match its payload")
    scope = actor_scope(
        conn,
        row.workspace_id,
        row.owner_id,
        "manage" if row.schedule_id is not None else permission_for(task),
    )
    if resolve_task(scope, task) != row.dataset_id:
        raise IngestionError("invalid_job_scope", "Job dataset does not match its resources")
    actor = scope.principal.actor
    with workspace_write(conn, row.workspace_id, settings) as before:
        if isinstance(task, IngestTask):
            if (
                row.upload_bytes is None
                or hashlib.sha256(row.upload_bytes).hexdigest() != task.file_sha256
            ):
                raise IngestionError("invalid_job_file", "Queued file digest does not match")
            reserve_source(before, len(row.upload_bytes))
            ident = ingest_bytes(
                conn,
                dataset_id=task.dataset_id,
                filename=task.filename,
                data=row.upload_bytes,
                mapping=task.mapping,
                feed_mode=task.feed_mode,
                storage_root=settings.storage_dir,
                actor=actor,
                quota_before=before,
            )
            return {"submission_id": str(ident)}
        if isinstance(task, ApproveTask):
            evidence = decide(
                conn,
                decision="approved",
                actor=actor,
                comparison_id=task.comparison_id,
                note=task.note,
                acknowledge_warnings=task.acknowledge_warnings,
            )
            return {
                key: evidence[key]
                for key in (
                    "decision_id",
                    "decision",
                    "submission_id",
                    "snapshot_id",
                    "snapshot_version",
                )
            }
        if isinstance(task, CompareTask):
            comparison_id = create_comparison(
                conn,
                task.run_id,
                snapshot_id=task.snapshot_id,
                reference_id=task.reference_id,
                actor=actor,
            )
            submission = conn.scalar(
                select(ValidationRun.submission_id).where(ValidationRun.id == task.run_id)
            )
            outcome = conn.scalar(
                select(ComparisonRun.projection_outcome).where(ComparisonRun.id == comparison_id)
            )
            return {
                "comparison_id": str(comparison_id),
                "submission_id": str(submission),
                "validation_run_id": str(task.run_id),
                "projection_outcome": outcome,
            }
        # Scheduled jobs process an unvalidated incoming submission only once.
        # This explicit row lock makes the check atomic with validation even if a
        # manual synchronous or asynchronous operation races the scheduler.
        if row.schedule_id is not None:
            status = conn.scalar(
                select(Submission.status)
                .where(Submission.id == task.submission_id)
                .with_for_update()
            )
            if status != "received":
                return {"submission_id": str(task.submission_id), "skipped": "already_processed"}
        run_id = validate_submission(conn, task.submission_id, task.contract_id, actor=actor)
        outcome = conn.scalar(select(ValidationRun.outcome).where(ValidationRun.id == run_id))
        result: dict[str, Any] = {
            "submission_id": str(task.submission_id),
            "validation_run_id": str(run_id),
            "outcome": outcome,
        }
        if isinstance(task, ProcessTask) and outcome in ("pass", "review"):
            # Atomic two-stage pipeline; never approves. If comparison fails the
            # validation rolls back too, so retry cannot create duplicate runs.
            comparison_id = create_comparison(conn, run_id, actor=actor)
            result["comparison_id"] = str(comparison_id)
            result["projection_outcome"] = conn.scalar(
                select(ComparisonRun.projection_outcome).where(ComparisonRun.id == comparison_id)
            )
        return result


def classify_error(exc: Exception) -> tuple[str, bool]:
    if isinstance(exc, IngestionError):
        # Domain errors are bounded application codes; no raw exception text is persisted.
        return exc.code[:64], exc.code == "storage_error"
    if isinstance(exc, (OperationalError, TimeoutError)):
        return "database_unavailable", True
    if isinstance(exc, DBAPIError):
        state = getattr(exc.orig, "sqlstate", "") or ""
        if state in {"40001", "40P01", "55P03", "57014"} or state.startswith("08"):
            return "database_retryable", True
        if exc.connection_invalidated:
            return "database_unavailable", True
    if isinstance(exc, SQLAlchemyError):
        return "database_error", False
    return "internal_error", False


def execute_claim(engine: Engine, settings: Settings, claim: Claim) -> str:
    try:
        with engine.begin() as conn:
            limits(conn, settings)
            row = (
                conn.execute(
                    select(ProcessingJob.__table__)
                    .where(
                        ProcessingJob.id == claim.job_id,
                        ProcessingJob.status == "running",
                        ProcessingJob.lease_token == claim.token,
                        ProcessingJob.lease_until > func.clock_timestamp(),
                    )
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return "lost"
            result = run_task(conn, row, settings)
            conn.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == row.id)
                .values(**terminal_values("succeeded", now(conn), result=result))
            )
            audit(
                conn,
                row.workspace_id,
                "job_succeeded",
                "processing_job",
                row.id,
                {"kind": row.kind, "attempts": row.attempts},
                actor=f"user:{row.owner_id}",
            )
        return "succeeded"
    except Exception as exc:
        # The business transaction has rolled back (or its commit succeeded but
        # acknowledgement was lost). Update only if we still own the claim.
        # A second DB outage leaves the durable running claim for lease recovery.
        code, retryable = classify_error(exc)
        with engine.begin() as conn:
            limits(conn, settings)
            failed_row = conn.execute(
                select(
                    ProcessingJob.id,
                    ProcessingJob.workspace_id,
                    ProcessingJob.owner_id,
                    ProcessingJob.attempts,
                    ProcessingJob.max_attempts,
                )
                .where(
                    ProcessingJob.id == claim.job_id,
                    ProcessingJob.status == "running",
                    ProcessingJob.lease_token == claim.token,
                )
                .with_for_update(skip_locked=True)
            ).one_or_none()
            if failed_row is None:
                return "lost"
            return fail_locked(conn, failed_row, code, retryable=retryable)
