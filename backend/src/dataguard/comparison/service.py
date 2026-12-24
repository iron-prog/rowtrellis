"""Persist comparisons and proposed datasets, without mutating accepted history."""

from dataclasses import asdict
from typing import Any, cast
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, func, insert, select

from dataguard.comparison.engine import (
    ENGINE_VERSION,
    Comparison,
    Record,
    compare,
    index_rows,
    record_key,
    schema_compatible,
    state_digest,
)
from dataguard.ingestion.types import MAX_ROWS, FeedMode, IngestionError, NormalizedRow
from dataguard.models import (
    ComparisonChange,
    ComparisonRecord,
    ComparisonRun,
    ContractVersion,
    Dataset,
    DatasetHead,
    Snapshot,
    SnapshotRecord,
    Submission,
    Supplier,
    ValidationRun,
    ValidationSummary,
)
from dataguard.validation.contract import ENGINE_VERSION as VALIDATION_ENGINE
from dataguard.validation.contract import Contract, contract_digest
from dataguard.validation.provenance import staging_digest
from dataguard.validation.service import audit, load_staging


def stored_contract(document: object) -> Contract:
    try:
        return Contract.model_validate(document)
    except ValidationError:
        raise IngestionError(
            "invalid_contract", "Historical contract format is unsupported"
        ) from None


def stored_index(
    conn: Connection, contract: Contract, baseline_id: UUID, *, preview: bool
) -> dict[str, Record]:
    if preview:
        query = (
            select(ComparisonRecord.record_key, ComparisonRecord.source_row, ComparisonRecord.data)
            .where(ComparisonRecord.comparison_id == baseline_id)
            .order_by(ComparisonRecord.record_key)
        )
    else:
        query = (
            select(SnapshotRecord.record_key, SnapshotRecord.source_row, SnapshotRecord.data)
            .where(SnapshotRecord.snapshot_id == baseline_id)
            .order_by(SnapshotRecord.record_key)
        )
    records = conn.execute(query.limit(MAX_ROWS + 1)).all()
    indexed = index_rows(contract, (NormalizedRow(row.source_row, row.data, ()) for row in records))
    if any(record_key(contract, row.data) != row.record_key for row in records):
        raise IngestionError(
            "invalid_baseline", "Stored reference keys do not match canonical keys"
        )
    return indexed


def load_baseline(
    conn: Connection, dataset_id: UUID, contract: Contract, ident: UUID, *, preview: bool
) -> dict[str, Record]:
    if preview:
        source = conn.execute(
            select(
                ContractVersion.rules,
                ComparisonRun.projection_outcome,
                ComparisonRun.projected_count,
                ComparisonRun.projected_sha256,
            )
            .select_from(ContractVersion)
            .join(ValidationRun, ValidationRun.contract_version_id == ContractVersion.id)
            .join(ComparisonRun, ComparisonRun.validation_run_id == ValidationRun.id)
            .where(ComparisonRun.id == ident, ComparisonRun.dataset_id == dataset_id)
        ).one_or_none()
        if source is None:
            raise IngestionError("unknown_reference", "Preview reference is not in this dataset")
        if source.projection_outcome not in ("pass", "review"):
            raise IngestionError(
                "blocked_reference", "Blocked proposals cannot be preview references"
            )
    else:
        source = conn.execute(
            select(
                ContractVersion.rules,
                Snapshot.comparison_id,
                ComparisonRun.projected_count,
                ComparisonRun.projected_sha256,
            )
            .select_from(ContractVersion)
            .join(ValidationRun, ValidationRun.contract_version_id == ContractVersion.id)
            .join(Snapshot, Snapshot.validation_run_id == ValidationRun.id)
            .outerjoin(ComparisonRun, ComparisonRun.id == Snapshot.comparison_id)
            .where(Snapshot.id == ident, Snapshot.dataset_id == dataset_id)
        ).one_or_none()
        if source is None:
            raise IngestionError("unknown_snapshot", "Accepted snapshot is not in this dataset")
    previous = stored_contract(source.rules)
    if not schema_compatible(previous, contract):
        raise IngestionError(
            "incompatible_contract", "Historical key or typed field shape has changed"
        )
    baseline = stored_index(conn, previous, ident, preview=preview)
    if (preview or source.comparison_id is not None) and (
        len(baseline) != source.projected_count or state_digest(baseline) != source.projected_sha256
    ):
        raise IngestionError(
            "invalid_baseline", "Stored proposal does not match its recorded state"
        )
    return baseline


def projection_findings(result: Comparison) -> list[dict[str, Any]]:
    findings = []
    for finding in result.validation.findings:
        item = asdict(finding)
        ordinal = finding.source_row
        item.pop("source_row")
        key = result.projection_keys[ordinal - 1] if ordinal is not None else None
        item.update(
            projection_ordinal=ordinal,
            record_key=key,
            source_row=result.projected[key].source_row if key is not None else None,
        )
        findings.append(item)
    return findings


def create_comparison(
    conn: Connection,
    run_id: UUID,
    *,
    snapshot_id: UUID | None = None,
    reference_id: UUID | None = None,
    actor: str = "local-cli",
) -> UUID:
    if snapshot_id is not None and reference_id is not None:
        raise IngestionError(
            "ambiguous_baseline", "Choose either accepted snapshot or preview reference"
        )
    evidence = conn.execute(
        select(
            ValidationRun.dataset_id,
            ValidationRun.submission_id,
            ValidationRun.status,
            ValidationRun.outcome,
            ValidationRun.row_count,
            ValidationSummary.engine_version,
            ValidationSummary.contract_sha256,
            ValidationSummary.staging_sha256,
            ValidationSummary.error_count,
            Submission.feed_mode,
            Submission.sha256,
            ContractVersion.rules,
        )
        .select_from(ValidationRun)
        .join(ValidationSummary, ValidationSummary.validation_run_id == ValidationRun.id)
        .join(Submission, Submission.id == ValidationRun.submission_id)
        .join(ContractVersion, ContractVersion.id == ValidationRun.contract_version_id)
        .where(ValidationRun.id == run_id)
    ).one_or_none()
    if evidence is None:
        raise IngestionError("unknown_validation", "Validation run does not exist")
    if (
        evidence.status != "succeeded"
        or evidence.outcome not in ("pass", "review")
        or evidence.error_count
    ):
        raise IngestionError(
            "blocked_validation", "Only successful nonblocked validations can be compared"
        )
    if evidence.staging_sha256 is None or evidence.engine_version != VALIDATION_ENGINE:
        raise IngestionError(
            "revalidation_required", "Revalidate submission with the current engine"
        )
    contract = stored_contract(evidence.rules)
    if contract_digest(contract) != evidence.contract_sha256:
        raise IngestionError("revalidation_required", "Contract differs from validation evidence")
    mapping, rows = load_staging(conn, evidence.submission_id)
    if (
        len(rows) != evidence.row_count
        or staging_digest(
            mapping, rows, feed_mode=evidence.feed_mode, source_sha256=evidence.sha256
        )
        != evidence.staging_sha256
    ):
        raise IngestionError(
            "revalidation_required", "Normalized data differs from validation evidence"
        )
    incoming = index_rows(contract, rows, allow_extra=contract.allow_extra_fields)

    # Approval uses the same dataset lock when moving the accepted head.
    workspace = conn.execute(
        select(Supplier.workspace_id)
        .join(Dataset, Dataset.supplier_id == Supplier.id)
        .where(Dataset.id == evidence.dataset_id)
        .with_for_update(of=Dataset, key_share=True)
    ).scalar_one()
    head = conn.execute(
        select(DatasetHead.snapshot_id).where(DatasetHead.dataset_id == evidence.dataset_id)
    ).scalar_one_or_none()
    mode = cast(FeedMode, evidence.feed_mode)
    baseline: dict[str, Record] = {}
    if reference_id is not None:
        kind = "preview"
        baseline = load_baseline(conn, evidence.dataset_id, contract, reference_id, preview=True)
    else:
        snapshot_id = snapshot_id if snapshot_id is not None else head
        if snapshot_id is not None:
            kind = "accepted"
            baseline = load_baseline(
                conn, evidence.dataset_id, contract, snapshot_id, preview=False
            )
        else:
            kind = "initial"
            if mode != "full":
                raise IngestionError(
                    "baseline_required", "Delta feed requires a historical baseline"
                )
    result = compare(contract, baseline, incoming, mode)
    counts = result.validation.counts
    ident = uuid4()
    conn.execute(
        insert(ComparisonRun).values(
            id=ident,
            dataset_id=evidence.dataset_id,
            validation_run_id=run_id,
            baseline_kind=kind,
            baseline_snapshot_id=snapshot_id,
            reference_comparison_id=reference_id,
            head_snapshot_id=head,
            feed_mode=mode,
            engine_version=ENGINE_VERSION,
            staging_sha256=evidence.staging_sha256,
            contract_sha256=evidence.contract_sha256,
            baseline_sha256=state_digest(baseline),
            projected_sha256=state_digest(result.projected),
            baseline_count=result.baseline_count,
            incoming_count=result.incoming_count,
            projected_count=len(result.projected),
            added=result.added,
            modified=result.modified,
            removed=result.removed,
            unchanged=result.unchanged,
            carried=result.carried,
            stored_change_count=len(result.changes),
            field_counts=result.field_counts,
            projection_outcome=result.validation.outcome,
            projection_error_count=counts["error"],
            projection_warning_count=counts["warning"],
            projection_info_count=counts["info"],
            projection_findings=projection_findings(result),
        )
    )
    records = sorted(result.projected.values(), key=lambda row: row.key)
    for offset in range(0, len(records), 500):
        conn.execute(
            insert(ComparisonRecord),
            [
                {
                    "comparison_id": ident,
                    "record_key": record.key,
                    "source_row": record.source_row,
                    "data": record.data,
                }
                for record in records[offset : offset + 500]
            ],
        )
    for offset in range(0, len(result.changes), 500):
        conn.execute(
            insert(ComparisonChange),
            [
                {
                    "comparison_id": ident,
                    "ordinal": index,
                    "record_key": change.key,
                    "kind": change.kind,
                    "changed_fields": list(change.fields),
                    "before_source_row": change.before.source_row if change.before else None,
                    "after_source_row": change.after.source_row if change.after else None,
                    "before_data": change.before.data if change.before else None,
                    "after_data": change.after.data if change.after else None,
                }
                for index, change in enumerate(result.changes[offset : offset + 500], start=offset)
            ],
        )
    audit(
        conn,
        workspace,
        "compared",
        "comparison_run",
        ident,
        {
            "validation_run_id": str(run_id),
            "baseline_kind": kind,
            "projection_outcome": result.validation.outcome,
            "added": result.added,
            "modified": result.modified,
            "removed": result.removed,
            "carried": result.carried,
        },
        actor=actor,
    )
    return ident


def comparison_report(
    conn: Connection,
    ident: UUID,
    *,
    include_values: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    summary = (
        conn.execute(
            select(
                ComparisonRun.__table__,
                ValidationRun.submission_id,
                ValidationRun.contract_version_id,
            )
            .select_from(ComparisonRun)
            .join(ValidationRun, ValidationRun.id == ComparisonRun.validation_run_id)
            .where(ComparisonRun.id == ident)
        )
        .mappings()
        .one_or_none()
    )
    if summary is None:
        raise IngestionError("unknown_comparison", "Comparison report does not exist")
    # Never fetch private old/new values for a default report.
    query = select(
        ComparisonChange.record_key,
        ComparisonChange.kind,
        ComparisonChange.changed_fields,
        ComparisonChange.before_source_row,
        ComparisonChange.after_source_row,
    )
    if include_values:
        query = query.add_columns(ComparisonChange.before_data, ComparisonChange.after_data)
    query = query.where(ComparisonChange.comparison_id == ident).order_by(ComparisonChange.ordinal)
    if limit is not None:
        stored = conn.scalar(
            select(func.count())
            .select_from(ComparisonChange)
            .where(ComparisonChange.comparison_id == ident)
        )
        query = query.limit(limit).offset(offset)
    changes = [dict(item) for item in conn.execute(query).mappings()]
    if limit is None:
        stored = len(changes)
    if stored != summary["stored_change_count"]:
        raise IngestionError("invalid_report", "Stored change count differs from summary")
    counts = {
        name: summary[name] for name in ("added", "modified", "removed", "unchanged", "carried")
    }
    change_count = counts["added"] + counts["modified"] + counts["removed"]
    projection_counts = {
        name: summary[f"projection_{name}_count"] for name in ("error", "warning", "info")
    }
    issues = summary["projection_findings"]
    ids = (
        "dataset_id",
        "submission_id",
        "validation_run_id",
        "contract_version_id",
        "baseline_snapshot_id",
        "reference_comparison_id",
        "head_snapshot_id",
    )
    return {
        "comparison_id": str(ident),
        **{name: str(summary[name]) if summary[name] is not None else None for name in ids},
        "baseline_kind": summary["baseline_kind"],
        "feed_mode": summary["feed_mode"],
        "engine_version": summary["engine_version"],
        "contract_sha256": summary["contract_sha256"],
        "staging_sha256": summary["staging_sha256"],
        "baseline_sha256": summary["baseline_sha256"],
        "projected_sha256": summary["projected_sha256"],
        "baseline_rows": summary["baseline_count"],
        "incoming_rows": summary["incoming_count"],
        "projected_rows": summary["projected_count"],
        "counts": counts,
        "field_change_counts": summary["field_counts"],
        "change_count": change_count,
        "stored_change_count": summary["stored_change_count"],
        "omitted_change_count": change_count - summary["stored_change_count"],
        "changes": changes,
        **(
            {
                "next_offset": offset + limit
                if offset + limit < max(summary["stored_change_count"], len(issues))
                else None
            }
            if limit is not None
            else {}
        ),
        "projection": {
            "outcome": summary["projection_outcome"],
            "counts": projection_counts,
            "omitted_issue_count": sum(projection_counts.values()) - len(issues),
            "findings": issues[offset : offset + limit] if limit is not None else issues,
        },
    }
