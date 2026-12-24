"""Transactional logical storage limits, not physical disk accounting.

All customer data-growing business transactions acquire one workspace advisory
lock before acquiring domain row locks. Read committed queries see the preceding
committed writer. Queue admission has its own global lock; workers do not take it.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, select, text

from dataguard.config import Settings
from dataguard.ingestion.types import IngestionError
from dataguard.models import ComparisonRun, Dataset, Submission, Supplier, ValidationRun

# Metadata counts avoid reading or detoasting private row contents. Legacy
# evidence lacks summary counts, so count actual legacy snapshot/issue rows.
_USAGE = text("""
WITH ds AS (SELECT d.id FROM datasets d JOIN suppliers s ON s.id=d.supplier_id
            WHERE s.workspace_id=:workspace),
sub AS (SELECT id, byte_size FROM submissions WHERE dataset_id IN (SELECT id FROM ds)),
vr AS (SELECT id FROM validation_runs WHERE dataset_id IN (SELECT id FROM ds)),
cr AS (SELECT id, projected_count, stored_change_count, projection_findings
       FROM comparison_runs WHERE dataset_id IN (SELECT id FROM ds)),
sn AS (SELECT id, comparison_id FROM snapshots WHERE dataset_id IN (SELECT id FROM ds))
SELECT
  coalesce((SELECT sum(byte_size) FROM sub),0) AS source_bytes,
  coalesce((SELECT sum(row_count) FROM ingestion_batches
      WHERE submission_id IN (SELECT id FROM sub)),0)
    + coalesce((SELECT sum(stored_issue_count) FROM validation_summaries
        WHERE validation_run_id IN (SELECT id FROM vr)),0)
    + (SELECT count(*) FROM issues WHERE validation_run_id IN
        (SELECT id FROM vr WHERE NOT EXISTS
         (SELECT 1 FROM validation_summaries vs WHERE vs.validation_run_id=vr.id)))
    + coalesce((SELECT sum(projected_count+stored_change_count
        +jsonb_array_length(projection_findings))
        FROM cr),0)
    + coalesce((SELECT sum(cr.projected_count) FROM sn JOIN cr ON cr.id=sn.comparison_id),0)
    + (SELECT count(*) FROM snapshot_records
        WHERE snapshot_id IN (SELECT id FROM sn WHERE comparison_id IS NULL))
    AS retained_rows,
  (SELECT count(*) FROM suppliers WHERE workspace_id=:workspace)
    + (SELECT count(*) FROM ds)
    + (SELECT count(*) FROM contract_versions WHERE dataset_id IN (SELECT id FROM ds))
    + (SELECT count(*) FROM sub)
    + (SELECT count(*) FROM vr)
    + (SELECT count(*) FROM cr)
    + (SELECT count(*) FROM sn) AS artifacts,
  (SELECT count(*) FROM processing_jobs WHERE workspace_id=:workspace) AS jobs
""")


def usage(conn: Connection, workspace: UUID, settings: Settings) -> dict[str, dict[str, int]]:
    row = conn.execute(_USAGE, {"workspace": workspace}).mappings().one()
    caps = {
        "source_bytes": settings.workspace_max_source_bytes,
        "retained_rows": settings.workspace_max_retained_rows,
        "artifacts": settings.workspace_max_artifacts,
        "jobs": settings.workspace_max_jobs,
    }
    return {name: {"used": int(row[name]), "limit": cap} for name, cap in caps.items()}


def quota_error(name: str) -> IngestionError:
    return IngestionError(
        "workspace_quota", f"Workspace {name.replace('_', ' ')} limit reached; contact the operator"
    )


def reserve_growth(before: dict[str, dict[str, int]], name: str, amount: int) -> None:
    item = before[name]
    if amount > 0 and item["used"] + amount > item["limit"]:
        raise quota_error(name)


def reserve_source(before: dict[str, dict[str, int]], size: int) -> None:
    reserve_growth(before, "source_bytes", size)
    reserve_growth(before, "artifacts", 1)


def reserve_ingestion(before: dict[str, dict[str, int]], size: int, rows: int) -> None:
    # Check before creating a filesystem entry. SQL rollback cannot roll back
    # an original file, so avoid creating known over-quota orphans.
    reserve_source(before, size)
    reserve_growth(before, "retained_rows", rows)


@contextmanager
def workspace_write(
    conn: Connection, workspace: UUID, settings: Settings
) -> Iterator[dict[str, dict[str, int]]]:
    # A hashed, namespaced bigint is distinct from the queue's admission key.
    # A hash collision would merely serialize unrelated workspaces.
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"dataguard.workspace-quota:{workspace}"},
    )
    before = usage(conn, workspace, settings)
    yield before
    after = usage(conn, workspace, settings)
    for name in ("source_bytes", "retained_rows", "artifacts"):
        item = after[name]
        if item["used"] > item["limit"] and item["used"] > before[name]["used"]:
            # The outer transaction rolls back all business changes, including
            # snapshot head movement. Existing over-limit workspaces can read,
            # reject and perform actions that do not increase an exceeded limit.
            raise quota_error(name)


def workspace_for(
    conn: Connection,
    kind: Literal["dataset", "submission", "validation", "comparison"],
    ident: UUID,
) -> UUID:
    # Trusted CLI only. HTTP and jobs already have a verified workspace scope.
    model: Any = {
        "dataset": Dataset,
        "submission": Submission,
        "validation": ValidationRun,
        "comparison": ComparisonRun,
    }[kind]
    query = select(Supplier.workspace_id).select_from(Dataset).join(Supplier)
    if kind != "dataset":
        query = query.join(model, model.dataset_id == Dataset.id).where(model.id == ident)
    else:
        query = query.where(Dataset.id == ident)
    workspace = conn.scalar(query)
    if workspace is None:
        raise IngestionError("unknown_resource", "Resource does not exist")
    return workspace
