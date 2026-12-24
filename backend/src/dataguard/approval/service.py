"""Atomic decision and promotion service. Caller owns the database transaction."""

from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import Connection, Row, func, insert, select, update

from dataguard.comparison.engine import ENGINE_VERSION, Record, compare, index_rows, state_digest
from dataguard.comparison.service import (
    comparison_report,
    load_baseline,
    projection_findings,
    stored_contract,
    stored_index,
)
from dataguard.ingestion.types import FeedMode, IngestionError
from dataguard.models import (
    Approval,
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
from dataguard.validation.contract import contract_digest
from dataguard.validation.provenance import staging_digest
from dataguard.validation.service import audit, load_staging

Decision = Literal["approved", "rejected"]


def review_text(actor: str, note: str | None) -> tuple[str, str | None]:
    actor = actor.strip()
    note = note.strip() if note is not None else None
    if not actor or len(actor) > 160 or not actor.isprintable():
        raise IngestionError(
            "invalid_actor", "Provide a printable operator name of 1–160 characters"
        )
    if note is not None and (
        not note
        or len(note) > 2000
        or any(not ch.isprintable() and ch not in "\n\t" for ch in note)
    ):
        raise IngestionError("invalid_note", "Provide a review note of 1–2000 characters")
    return actor, note


def decision_report(conn: Connection, decision_id: UUID) -> dict[str, Any]:
    row = (
        conn.execute(
            select(
                Approval.__table__,
                ValidationRun.dataset_id,
                ValidationRun.submission_id.label("run_submission_id"),
                Snapshot.id.label("snapshot_id"),
                Snapshot.version.label("snapshot_version"),
            )
            .select_from(Approval)
            .join(ValidationRun, ValidationRun.id == Approval.validation_run_id)
            .outerjoin(Snapshot, Snapshot.validation_run_id == Approval.validation_run_id)
            .where(Approval.id == decision_id)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise IngestionError("unknown_decision", "Approval decision does not exist")
    return {
        "decision_id": str(decision_id),
        "dataset_id": str(row["dataset_id"]),
        "submission_id": str(row["run_submission_id"]),
        "validation_run_id": str(row["validation_run_id"]),
        "comparison_id": str(row["comparison_id"]) if row["comparison_id"] else None,
        "decision": row["decision"],
        "validation_outcome": row["run_outcome"],
        "projection_outcome": row["projection_outcome"],
        "actor": row["actor"],
        "note": row["note"],
        "warnings_acknowledged": row["warnings_acknowledged"],
        "snapshot_id": str(row["snapshot_id"]) if row["snapshot_id"] else None,
        "snapshot_version": row["snapshot_version"],
        "legacy": row["submission_id"] is None,
        "created_at": row["created_at"].isoformat(),
    }


def _previous_decision(conn: Connection, submission_id: UUID) -> Row[Any] | None:
    return conn.execute(
        select(
            Approval.id,
            Approval.submission_id,
            Approval.validation_run_id,
            Approval.comparison_id,
            Approval.decision,
            Approval.actor,
            Approval.note,
            Approval.warnings_acknowledged,
        )
        .join(ValidationRun, ValidationRun.id == Approval.validation_run_id)
        .where(ValidationRun.submission_id == submission_id)
        .order_by(Approval.id)
        .limit(1)
    ).one_or_none()


def _verified_materialization(
    conn: Connection, proposal: Row[Any], evidence: Row[Any], head: UUID | None
) -> tuple[dict[str, Record], dict[str, UUID]]:
    """Recompute the exact approved projection and origin of every record."""
    if proposal.engine_version != ENGINE_VERSION or evidence.engine_version != VALIDATION_ENGINE:
        raise IngestionError("revalidation_required", "Validation or comparison engine has changed")
    contract = stored_contract(evidence.rules)
    if (
        evidence.contract_sha256 != proposal.contract_sha256
        or contract_digest(contract) != proposal.contract_sha256
        or evidence.staging_sha256 != proposal.staging_sha256
        or evidence.feed_mode != proposal.feed_mode
    ):
        raise IngestionError("revalidation_required", "Contract or validation evidence has changed")
    mapping, rows = load_staging(conn, evidence.submission_id)
    if (
        len(rows) != evidence.row_count
        or staging_digest(
            mapping, rows, feed_mode=evidence.feed_mode, source_sha256=evidence.sha256
        )
        != proposal.staging_sha256
    ):
        raise IngestionError("revalidation_required", "Staged input differs from reviewed evidence")
    incoming = index_rows(contract, rows, allow_extra=contract.allow_extra_fields)
    baseline: dict[str, Record] = {}
    origins: dict[str, UUID] = {}
    if head is not None:
        baseline = load_baseline(conn, evidence.dataset_id, contract, head, preview=False)
        stored_origins = dict(
            conn.execute(
                select(SnapshotRecord.record_key, SnapshotRecord.source_submission_id).where(
                    SnapshotRecord.snapshot_id == head
                )
            )
            .tuples()
            .all()
        )
        if set(stored_origins) != baseline.keys() or any(
            value is None for value in stored_origins.values()
        ):
            raise IngestionError(
                "invalid_baseline", "Accepted snapshot is missing original row lineage"
            )
        origins = {key: value for key, value in stored_origins.items() if value is not None}
    if (
        len(baseline) != proposal.baseline_count
        or state_digest(baseline) != proposal.baseline_sha256
    ):
        raise IngestionError("stale_baseline", "Accepted baseline differs from reviewed evidence")
    result = compare(contract, baseline, incoming, cast(FeedMode, proposal.feed_mode))
    stored = stored_index(conn, contract, proposal.id, preview=True)
    # The content digest deliberately excludes row coordinates; exact equality
    # also verifies source rows and prevents substituting another origin.
    counts = result.validation.counts
    if (
        stored != result.projected
        or len(stored) != proposal.projected_count
        or state_digest(stored) != proposal.projected_sha256
        or result.incoming_count != proposal.incoming_count
        or (result.added, result.modified, result.removed, result.unchanged, result.carried)
        != (
            proposal.added,
            proposal.modified,
            proposal.removed,
            proposal.unchanged,
            proposal.carried,
        )
        or result.field_counts != proposal.field_counts
        or result.validation.outcome != proposal.projection_outcome
        or (counts["error"], counts["warning"], counts["info"])
        != (
            proposal.projection_error_count,
            proposal.projection_warning_count,
            proposal.projection_info_count,
        )
        or projection_findings(result) != proposal.projection_findings
    ):
        raise IngestionError(
            "invalid_proposal", "Stored comparison does not match recomputed evidence"
        )
    reviewed = comparison_report(conn, proposal.id, include_values=True)["changes"]
    changes = [
        {
            "record_key": change.key,
            "kind": change.kind,
            "changed_fields": list(change.fields),
            "before_source_row": change.before.source_row if change.before else None,
            "after_source_row": change.after.source_row if change.after else None,
            "before_data": change.before.data if change.before else None,
            "after_data": change.after.data if change.after else None,
        }
        for change in result.changes
    ]
    if reviewed != changes:
        raise IngestionError(
            "invalid_proposal", "Stored change details differ from recomputed evidence"
        )
    origins.update({key: evidence.submission_id for key in incoming})
    return stored, {key: origins[key] for key in stored}


def decide(
    conn: Connection,
    *,
    decision: Decision,
    actor: str,
    note: str | None = None,
    comparison_id: UUID | None = None,
    run_id: UUID | None = None,
    acknowledge_warnings: bool = False,
) -> dict[str, Any]:
    actor, note = review_text(actor, note)
    if decision not in ("approved", "rejected"):
        raise IngestionError("invalid_decision", "Choose approval or rejection")
    if (comparison_id is None) == (run_id is None) or (
        decision == "approved" and comparison_id is None
    ):
        raise IngestionError(
            "invalid_target", "Approve a comparison or reject exactly one comparison or validation"
        )
    if decision == "rejected" and (note is None or acknowledge_warnings):
        raise IngestionError(
            "rejection_reason_required",
            "Rejection requires a reason and no warning acknowledgement",
        )
    proposal = None
    if comparison_id is not None:
        proposal = conn.execute(
            select(ComparisonRun.__table__).where(ComparisonRun.id == comparison_id)
        ).one_or_none()
        if proposal is None:
            raise IngestionError("unknown_comparison", "Comparison does not exist")
        run_id = proposal.validation_run_id
    # Serialize with revalidation and other decisions on this submission first,
    # then serialize accepted-head movement and contract publication on its dataset.
    evidence = conn.execute(
        select(
            ValidationRun.id,
            ValidationRun.dataset_id,
            ValidationRun.submission_id,
            ValidationRun.status.label("run_status"),
            ValidationRun.outcome,
            ValidationRun.row_count,
            ValidationRun.contract_version_id,
            Submission.status.label("submission_status"),
            Submission.latest_validation_run_id,
            Submission.feed_mode,
            Submission.sha256,
            ValidationSummary.engine_version,
            ValidationSummary.contract_sha256,
            ValidationSummary.staging_sha256,
            ValidationSummary.error_count,
            ContractVersion.rules,
        )
        .select_from(ValidationRun)
        .join(Submission, Submission.id == ValidationRun.submission_id)
        .join(ContractVersion, ContractVersion.id == ValidationRun.contract_version_id)
        .outerjoin(ValidationSummary, ValidationSummary.validation_run_id == ValidationRun.id)
        .where(ValidationRun.id == run_id)
        .with_for_update(of=Submission)
    ).one_or_none()
    if evidence is None:
        raise IngestionError("unknown_validation", "Validation run does not exist")
    previous = _previous_decision(conn, evidence.submission_id)
    if previous is not None:
        if previous.submission_id is not None and (
            previous.validation_run_id,
            previous.comparison_id,
            previous.decision,
            previous.actor,
            previous.note,
            previous.warnings_acknowledged,
        ) == (run_id, comparison_id, decision, actor, note, acknowledge_warnings):
            return decision_report(conn, previous.id)
        raise IngestionError("decision_exists", "Submission already has a final decision")
    if evidence.latest_validation_run_id != run_id:
        raise IngestionError(
            "stale_validation", "Use the latest validation; revalidate legacy ambiguous runs"
        )
    expected_state = {"pass": "ready", "review": "review", "block": "blocked"}
    if (
        evidence.run_status != "succeeded"
        or evidence.outcome not in expected_state
        or evidence.submission_status != expected_state[evidence.outcome]
    ):
        raise IngestionError(
            "invalid_submission_state", "Submission has no completed reviewable validation"
        )
    workspace = conn.execute(
        select(Supplier.workspace_id)
        .join(Dataset, Dataset.supplier_id == Supplier.id)
        .where(Dataset.id == evidence.dataset_id)
        .with_for_update(of=Dataset, key_share=True)
    ).scalar_one()
    head = conn.scalar(
        select(DatasetHead.snapshot_id).where(DatasetHead.dataset_id == evidence.dataset_id)
    )

    snapshot_id = None
    version = 1
    records: dict[str, Record] = {}
    origins: dict[str, UUID] = {}
    if decision == "approved":
        proposal = cast(Row[Any], proposal)
        if proposal.baseline_kind == "preview":
            raise IngestionError(
                "preview_not_approvable", "Compare against the accepted head, not a preview"
            )
        if (
            evidence.outcome == "block"
            or evidence.error_count != 0
            or proposal.projection_outcome == "block"
        ):
            raise IngestionError(
                "blocked_approval", "Blocked validation or projection cannot be approved"
            )
        if (
            proposal.head_snapshot_id != head
            or proposal.baseline_snapshot_id != head
            or (head is None and proposal.baseline_kind != "initial")
            or (head is not None and proposal.baseline_kind != "accepted")
        ):
            raise IngestionError("stale_baseline", "Accepted head changed; create a new comparison")
        latest_contract = conn.scalar(
            select(ContractVersion.id)
            .where(ContractVersion.dataset_id == evidence.dataset_id)
            .order_by(ContractVersion.version.desc())
            .limit(1)
        )
        if latest_contract != evidence.contract_version_id:
            raise IngestionError(
                "stale_contract", "Validate and compare using the latest published contract"
            )
        needs_ack = evidence.outcome == "review" or proposal.projection_outcome == "review"
        if needs_ack and (not acknowledge_warnings or note is None):
            raise IngestionError(
                "warnings_require_acknowledgement", "Acknowledge warnings and provide a review note"
            )
        if not needs_ack and acknowledge_warnings:
            raise IngestionError(
                "unexpected_acknowledgement", "There are no warnings to acknowledge"
            )
        if head is not None:
            previous_version = conn.scalar(select(Snapshot.version).where(Snapshot.id == head))
            if previous_version is None:
                raise IngestionError(
                    "legacy_head",
                    "Legacy head lacks verified provenance; explicit reconciliation is required",
                )
            version = previous_version + 1
        records, origins = _verified_materialization(conn, proposal, evidence, head)
        snapshot_id = uuid4()

    ident = uuid4()
    conn.execute(
        insert(Approval).values(
            id=ident,
            validation_run_id=run_id,
            run_status=evidence.run_status,
            run_outcome=evidence.outcome,
            decision=decision,
            actor=actor,
            note=note,
            submission_id=evidence.submission_id,
            comparison_id=comparison_id,
            projection_outcome=proposal.projection_outcome if proposal is not None else None,
            warnings_acknowledged=acknowledge_warnings,
        )
    )
    if snapshot_id is not None:
        conn.execute(
            insert(Snapshot).values(
                id=snapshot_id,
                dataset_id=evidence.dataset_id,
                validation_run_id=run_id,
                comparison_id=comparison_id,
                parent_snapshot_id=head,
                version=version,
            )
        )
        keys = sorted(records)
        for offset in range(0, len(keys), 500):
            conn.execute(
                insert(SnapshotRecord),
                [
                    {
                        "snapshot_id": snapshot_id,
                        "dataset_id": evidence.dataset_id,
                        "record_key": key,
                        "source_row": records[key].source_row,
                        "source_submission_id": origins[key],
                        "data": records[key].data,
                    }
                    for key in keys[offset : offset + 500]
                ],
            )
        if head is None:
            conn.execute(
                insert(DatasetHead).values(dataset_id=evidence.dataset_id, snapshot_id=snapshot_id)
            )
        else:
            conn.execute(
                update(DatasetHead)
                .where(DatasetHead.dataset_id == evidence.dataset_id)
                .values(snapshot_id=snapshot_id, updated_at=func.now())
            )
    conn.execute(
        update(Submission)
        .where(Submission.id == evidence.submission_id)
        .values(status="accepted" if snapshot_id is not None else "rejected")
    )
    audit(
        conn,
        workspace,
        decision,
        "approval",
        ident,
        {
            "submission_id": str(evidence.submission_id),
            "comparison_id": str(comparison_id) if comparison_id else None,
            "snapshot_id": str(snapshot_id) if snapshot_id else None,
            "parent_snapshot_id": str(head) if head else None,
            "warnings_acknowledged": acknowledge_warnings,
        },
        actor=actor,
    )
    return decision_report(conn, ident)
