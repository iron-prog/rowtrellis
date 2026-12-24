"""Bounded local review queue, accepted history, and explicit row retrieval."""

import re
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, func, select

from dataguard.comparison.engine import Record, state_digest
from dataguard.comparison.service import stored_contract, stored_index
from dataguard.ingestion.types import IngestionError
from dataguard.models import (
    Approval,
    ComparisonRun,
    ContractVersion,
    Dataset,
    DatasetHead,
    Snapshot,
    SnapshotRecord,
    Submission,
    ValidationRun,
)
from dataguard.validation.contract import Contract, contract_digest


def _page(limit: int, offset: int = 0, *, maximum: int = 100) -> None:
    if not 1 <= limit <= maximum or not 0 <= offset <= 100_000:
        raise IngestionError("invalid_page", f"Limit must be 1–{maximum} and offset 0–100000")


def _dataset(conn: Connection, ident: UUID) -> None:
    if conn.scalar(select(Dataset.id).where(Dataset.id == ident)) is None:
        raise IngestionError("unknown_dataset", "Dataset does not exist")


def review_queue(
    conn: Connection, dataset_id: UUID, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    _page(limit, offset)
    _dataset(conn, dataset_id)
    # One row per pending submission. A comparison suggestion is never an
    # approval target chosen implicitly; the caller explicitly reviews its ID.
    latest_comparison = (
        select(ComparisonRun.id)
        .where(ComparisonRun.validation_run_id == Submission.latest_validation_run_id)
        .order_by(ComparisonRun.created_at.desc(), ComparisonRun.id.desc())
        .limit(1)
        .correlate(Submission)
        .scalar_subquery()
    )
    rows = conn.execute(
        select(
            Submission.id,
            Submission.status,
            Submission.latest_validation_run_id,
            ValidationRun.outcome,
            ComparisonRun.id.label("comparison_id"),
            ComparisonRun.baseline_kind,
            ComparisonRun.projection_outcome,
        )
        .select_from(Submission)
        .outerjoin(ValidationRun, ValidationRun.id == Submission.latest_validation_run_id)
        .outerjoin(ComparisonRun, ComparisonRun.id == latest_comparison)
        .where(
            Submission.dataset_id == dataset_id,
            Submission.status.in_(["ready", "review", "blocked"]),
        )
        .order_by(Submission.created_at.desc(), Submission.id.desc())
        .limit(limit + 1)
        .offset(offset)
    ).all()
    return {
        "dataset_id": str(dataset_id),
        "pending": [
            {
                "submission_id": str(row.id),
                "status": row.status,
                "validation_run_id": str(row.latest_validation_run_id)
                if row.latest_validation_run_id
                else None,
                "validation_outcome": row.outcome,
                "comparison_id": str(row.comparison_id) if row.comparison_id else None,
                "baseline_kind": row.baseline_kind,
                "projection_outcome": row.projection_outcome,
            }
            for row in rows[:limit]
        ],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def snapshot_history(
    conn: Connection, dataset_id: UUID, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    _page(limit, offset)
    _dataset(conn, dataset_id)
    head = conn.scalar(select(DatasetHead.snapshot_id).where(DatasetHead.dataset_id == dataset_id))
    rows = conn.execute(
        select(
            Snapshot.id,
            Snapshot.version,
            Snapshot.parent_snapshot_id,
            Snapshot.comparison_id,
            Snapshot.created_at,
            ComparisonRun.projected_count,
            ComparisonRun.projected_sha256,
        )
        .outerjoin(ComparisonRun, ComparisonRun.id == Snapshot.comparison_id)
        .where(Snapshot.dataset_id == dataset_id)
        .order_by(
            Snapshot.version.desc().nulls_last(), Snapshot.created_at.desc(), Snapshot.id.desc()
        )
        .limit(limit + 1)
        .offset(offset)
    ).all()
    return {
        "dataset_id": str(dataset_id),
        "head_snapshot_id": str(head) if head else None,
        "snapshots": [
            {
                "snapshot_id": str(row.id),
                "version": row.version,
                "parent_snapshot_id": str(row.parent_snapshot_id)
                if row.parent_snapshot_id
                else None,
                "comparison_id": str(row.comparison_id) if row.comparison_id else None,
                "row_count": row.projected_count,
                "state_sha256": row.projected_sha256,
                "created_at": row.created_at.isoformat(),
                "legacy": row.comparison_id is None,
            }
            for row in rows[:limit]
        ],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def verified_snapshot(
    conn: Connection, snapshot_id: UUID, *, require_values: bool = False
) -> tuple[Any, Contract | None, dict[str, Record]]:
    row = (
        conn.execute(
            select(
                Snapshot.__table__,
                ComparisonRun.projected_count,
                ComparisonRun.projected_sha256,
                ComparisonRun.contract_sha256,
                ContractVersion.rules,
                ValidationRun.submission_id,
                ValidationRun.contract_version_id,
                Approval.id.label("decision_id"),
            )
            .select_from(Snapshot)
            .join(ValidationRun, ValidationRun.id == Snapshot.validation_run_id)
            .join(ContractVersion, ContractVersion.id == ValidationRun.contract_version_id)
            .join(Approval, Approval.validation_run_id == Snapshot.validation_run_id)
            .outerjoin(ComparisonRun, ComparisonRun.id == Snapshot.comparison_id)
            .where(Snapshot.id == snapshot_id)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise IngestionError("unknown_snapshot", "Snapshot does not exist")
    legacy = row["comparison_id"] is None
    if legacy and require_values:
        raise IngestionError("legacy_snapshot", "Legacy snapshot has no verified materialization")
    contract = None
    records: dict[str, Record] = {}
    if not legacy:
        # Detect corruption even when retrieving metadata alone. Digest excludes
        # coordinates; database constraints protect Phase 5 row origins.
        contract = stored_contract(row["rules"])
        if contract_digest(contract) != row["contract_sha256"]:
            raise IngestionError(
                "invalid_snapshot", "Snapshot contract differs from approved evidence"
            )
        records = stored_index(conn, contract, snapshot_id, preview=False)
        if (
            len(records) != row["projected_count"]
            or state_digest(records) != row["projected_sha256"]
        ):
            raise IngestionError(
                "invalid_snapshot", "Snapshot differs from its approved materialization"
            )
    return row, contract, records


def snapshot_report(
    conn: Connection,
    snapshot_id: UUID,
    *,
    include_values: bool = False,
    limit: int = 100,
    after_key: str | None = None,
) -> dict[str, Any]:
    _page(limit, maximum=1000)
    if after_key is not None and (
        not include_values or re.fullmatch(r"[0-9a-f]{64}", after_key) is None
    ):
        raise IngestionError(
            "invalid_cursor", "Row cursor must be a SHA-256 key with explicit value retrieval"
        )
    row, _, _ = verified_snapshot(conn, snapshot_id, require_values=include_values)
    legacy = row["comparison_id"] is None
    count = (
        conn.scalar(
            select(func.count())
            .select_from(SnapshotRecord)
            .where(SnapshotRecord.snapshot_id == snapshot_id)
        )
        if legacy
        else row["projected_count"]
    )
    result: dict[str, Any] = {
        "snapshot_id": str(snapshot_id),
        "dataset_id": str(row["dataset_id"]),
        "version": row["version"],
        "parent_snapshot_id": str(row["parent_snapshot_id"]) if row["parent_snapshot_id"] else None,
        "comparison_id": str(row["comparison_id"]) if row["comparison_id"] else None,
        "validation_run_id": str(row["validation_run_id"]),
        "submission_id": str(row["submission_id"]),
        "decision_id": str(row["decision_id"]),
        "contract_id": str(row["contract_version_id"]),
        "contract_sha256": row["contract_sha256"],
        "state_sha256": row["projected_sha256"],
        "row_count": count,
        "legacy": legacy,
        "created_at": row["created_at"].isoformat(),
    }
    if include_values:
        query = select(
            SnapshotRecord.record_key,
            SnapshotRecord.source_submission_id,
            SnapshotRecord.source_row,
            SnapshotRecord.data,
        ).where(SnapshotRecord.snapshot_id == snapshot_id)
        if after_key is not None:
            query = query.where(SnapshotRecord.record_key > after_key)
        page = conn.execute(query.order_by(SnapshotRecord.record_key).limit(limit + 1)).all()
        result["records"] = [
            {
                "record_key": item.record_key,
                "source_submission_id": str(item.source_submission_id),
                "source_row": item.source_row,
                "data": item.data,
            }
            for item in page[:limit]
        ]
        result["next_after_key"] = page[limit - 1].record_key if len(page) > limit else None
    return result


def current_snapshot(conn: Connection, dataset_id: UUID) -> dict[str, Any]:
    _dataset(conn, dataset_id)
    ident = conn.scalar(select(DatasetHead.snapshot_id).where(DatasetHead.dataset_id == dataset_id))
    return (
        snapshot_report(conn, ident)
        if ident
        else {"dataset_id": str(dataset_id), "snapshot_id": None}
    )
