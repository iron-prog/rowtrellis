"""Local ingestion transaction and reproducible reports."""

from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, func, select
from sqlalchemy import insert as sa_insert
from sqlalchemy.dialects.postgresql import insert

from dataguard.ingestion.normalize import prepare_bytes, prepare_file
from dataguard.ingestion.storage import store_original
from dataguard.ingestion.types import FeedMode, IngestionError, MappingSpec, PreparedFile
from dataguard.models import (
    AuditEvent,
    Dataset,
    IngestionBatch,
    NormalizedRecord,
    Submission,
    Supplier,
    Workspace,
)
from dataguard.operations.quota import reserve_ingestion


def init_dataset(
    conn: Connection,
    *,
    workspace_slug: str,
    workspace_name: str,
    supplier_name: str,
    dataset_slug: str,
    dataset_name: str,
) -> UUID:
    for value, limit in (
        (workspace_slug, 100),
        (dataset_slug, 100),
        (workspace_name, 160),
        (supplier_name, 160),
        (dataset_name, 160),
    ):
        if not value or len(value) > limit or value != value.strip() or "\x00" in value:
            raise IngestionError("invalid_dataset", "Dataset or workspace identifier is invalid")
    # Idempotent on natural keys. Existing names are not silently overwritten.
    conn.execute(
        insert(Workspace)
        .values(id=uuid4(), slug=workspace_slug, name=workspace_name)
        .on_conflict_do_nothing(index_elements=[Workspace.slug])
    )
    workspace = conn.execute(
        select(Workspace.id, Workspace.name).where(Workspace.slug == workspace_slug)
    ).one()
    if workspace.name != workspace_name:
        raise IngestionError("name_conflict", "Workspace slug has a different name")
    conn.execute(
        insert(Supplier)
        .values(id=uuid4(), workspace_id=workspace.id, name=supplier_name)
        .on_conflict_do_nothing(index_elements=[Supplier.workspace_id, Supplier.name])
    )
    supplier_id = conn.execute(
        select(Supplier.id).where(
            Supplier.workspace_id == workspace.id, Supplier.name == supplier_name
        )
    ).scalar_one()
    conn.execute(
        insert(Dataset)
        .values(id=uuid4(), supplier_id=supplier_id, slug=dataset_slug, name=dataset_name)
        .on_conflict_do_nothing(index_elements=[Dataset.supplier_id, Dataset.slug])
    )
    dataset = conn.execute(
        select(Dataset.id, Dataset.name).where(
            Dataset.supplier_id == supplier_id, Dataset.slug == dataset_slug
        )
    ).one()
    if dataset.name != dataset_name:
        raise IngestionError("name_conflict", "Dataset slug has a different name")
    return UUID(str(dataset.id))


def ingest(
    conn: Connection,
    *,
    dataset_id: UUID,
    path: Path,
    mapping: MappingSpec,
    feed_mode: FeedMode,
    storage_root: Path,
    actor: str = "local-cli",
    quota_before: dict[str, dict[str, int]] | None = None,
) -> UUID:
    workspace = _workspace(conn, dataset_id, feed_mode)
    prepared = prepare_file(path, mapping)
    if quota_before is not None:
        reserve_ingestion(quota_before, len(prepared.data), len(prepared.rows))
    return _persist(conn, dataset_id, workspace, prepared, feed_mode, storage_root, actor)


def ingest_bytes(
    conn: Connection,
    *,
    dataset_id: UUID,
    filename: str,
    data: bytes,
    mapping: MappingSpec,
    feed_mode: FeedMode,
    storage_root: Path,
    actor: str,
    quota_before: dict[str, dict[str, int]] | None = None,
) -> UUID:
    workspace = _workspace(conn, dataset_id, feed_mode)
    prepared = prepare_bytes(filename, data, mapping)
    if quota_before is not None:
        reserve_ingestion(quota_before, len(prepared.data), len(prepared.rows))
    return _persist(conn, dataset_id, workspace, prepared, feed_mode, storage_root, actor)


def _workspace(conn: Connection, dataset_id: UUID, feed_mode: FeedMode) -> UUID:
    workspace_id = conn.execute(
        select(Supplier.workspace_id)
        .join(Dataset, Dataset.supplier_id == Supplier.id)
        .where(Dataset.id == dataset_id)
    ).scalar_one_or_none()
    if workspace_id is None:
        raise IngestionError("unknown_dataset", "Dataset does not exist")
    if feed_mode not in ("full", "delta"):
        raise IngestionError("invalid_feed", "Feed mode must be full or delta")
    return workspace_id


def _persist(
    conn: Connection,
    dataset_id: UUID,
    workspace_id: UUID,
    prepared: PreparedFile,
    feed_mode: FeedMode,
    storage_root: Path,
    actor: str,
) -> UUID:
    key = store_original(storage_root, prepared)
    # All metadata, rows, and audit event share the caller's transaction.
    submission_id = uuid4()
    conn.execute(
        sa_insert(Submission).values(
            id=submission_id,
            dataset_id=dataset_id,
            original_name=prepared.original_name,
            storage_key=key,
            sha256=prepared.sha256,
            byte_size=len(prepared.data),
            feed_mode=feed_mode,
            status="received",
        )
    )
    invalid = sum(bool(row.findings) for row in prepared.rows)
    issue_count = sum(len(row.findings) for row in prepared.rows)
    conn.execute(
        sa_insert(IngestionBatch).values(
            submission_id=submission_id,
            file_format=prepared.table.format,
            sheet=prepared.table.sheet,
            headers=list(prepared.table.headers),
            mapping=prepared.mapping.model_dump(mode="json"),
            row_count=len(prepared.rows),
            blank_rows=prepared.table.blank_rows,
            invalid_rows=invalid,
            issue_count=issue_count,
        )
    )
    for offset in range(0, len(prepared.rows), 500):
        part = prepared.rows[offset : offset + 500]
        conn.execute(
            sa_insert(NormalizedRecord),
            [
                {
                    "submission_id": submission_id,
                    "source_row": row.source_row,
                    "data": row.values,
                    "findings": [asdict(item) for item in row.findings],
                }
                for row in part
            ],
        )
    conn.execute(
        sa_insert(AuditEvent).values(
            id=uuid4(),
            workspace_id=workspace_id,
            actor=actor,
            action="normalized",
            entity_type="submission",
            entity_id=submission_id,
            details={"row_count": len(prepared.rows), "invalid_rows": invalid},
        )
    )
    return submission_id


def report(
    conn: Connection,
    submission_id: UUID,
    *,
    include_values: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    batch = (
        conn.execute(
            select(
                IngestionBatch.__table__,
                Submission.sha256,
                Submission.dataset_id,
                Submission.feed_mode,
            )
            .join(Submission, Submission.id == IngestionBatch.submission_id)
            .where(IngestionBatch.submission_id == submission_id)
        )
        .mappings()
        .one_or_none()
    )
    if batch is None:
        raise IngestionError("unknown_submission", "Normalized submission does not exist")
    mapping = MappingSpec.model_validate(batch["mapping"])
    mapped = {column.source for column in mapping.columns}
    result: dict[str, Any] = {
        "submission_id": str(batch["submission_id"]),
        "dataset_id": str(batch["dataset_id"]),
        "sha256": batch["sha256"],
        "feed_mode": batch["feed_mode"],
        "format": batch["file_format"],
        "sheet": batch["sheet"],
        "rows": batch["row_count"],
        "blank_rows": batch["blank_rows"],
        "invalid_rows": batch["invalid_rows"],
        "issue_count": batch["issue_count"],
        "unmapped_headers": [header for header in batch["headers"] if header not in mapped],
        "findings": [],
    }
    query = select(NormalizedRecord.source_row, NormalizedRecord.findings)
    if include_values:
        query = query.add_columns(NormalizedRecord.data)
    else:
        query = query.where(func.jsonb_array_length(NormalizedRecord.findings) > 0)
    query = query.where(NormalizedRecord.submission_id == submission_id).order_by(
        NormalizedRecord.source_row
    )
    if limit is not None:
        page = conn.execute(query.limit(limit + 1).offset(offset)).all()
        result["next_offset"] = offset + limit if len(page) > limit else None
        records = page[:limit]
    else:
        records = conn.execute(query).all()
    if include_values:
        result["normalized_rows"] = []
    for record in records:
        if record.findings:
            result["findings"].append({"source_row": record.source_row, "fields": record.findings})
        if include_values:
            result["normalized_rows"].append(
                {"source_row": record.source_row, "data": record.data, "findings": record.findings}
            )
    return result
