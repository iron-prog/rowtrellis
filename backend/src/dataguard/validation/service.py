"""Local synchronous contract publication and atomic validation transactions."""

from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, func, insert, select, update

from dataguard.ingestion.types import (
    MAX_CELLS,
    MAX_ROWS,
    IngestionError,
    MappingSpec,
    NormalizedRow,
)
from dataguard.ingestion.types import Finding as ConversionFinding
from dataguard.models import (
    Approval,
    AuditEvent,
    ContractVersion,
    Dataset,
    IngestionBatch,
    Issue,
    NormalizedRecord,
    Submission,
    Supplier,
    ValidationRun,
    ValidationSummary,
)
from dataguard.validation.contract import ENGINE_VERSION, Contract, contract_digest
from dataguard.validation.engine import NORMALIZATION_CODES, validate
from dataguard.validation.provenance import staging_digest

STATUS_BY_OUTCOME = {"pass": "ready", "review": "review", "block": "blocked"}


def audit(
    conn: Connection,
    workspace_id: UUID,
    action: str,
    entity_type: str,
    entity_id: UUID,
    details: dict[str, Any],
    *,
    actor: str = "local-cli",
) -> None:
    conn.execute(
        insert(AuditEvent).values(
            id=uuid4(),
            workspace_id=workspace_id,
            actor=actor,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details,
        )
    )


def publish_contract(
    conn: Connection, dataset_id: UUID, contract: Contract, *, actor: str = "local-cli"
) -> dict[str, Any]:
    # Lock the dataset while allocating the next version. Concurrent publishers
    # cannot allocate the same version; identical latest content is idempotent.
    # Revalidate the model: its nested arrays are mutable despite frozen fields.
    contract = Contract.model_validate(contract.model_dump(mode="json"))
    workspace = conn.execute(
        select(Supplier.workspace_id)
        .join(Dataset, Dataset.supplier_id == Supplier.id)
        .where(Dataset.id == dataset_id)
        .with_for_update(of=Dataset, key_share=True)
    ).scalar_one_or_none()
    if workspace is None:
        raise IngestionError("unknown_dataset", "Dataset does not exist")
    digest = contract_digest(contract)
    latest = conn.execute(
        select(ContractVersion.id, ContractVersion.version, ContractVersion.rules)
        .where(ContractVersion.dataset_id == dataset_id)
        .order_by(ContractVersion.version.desc())
        .limit(1)
    ).one_or_none()
    version = 1 if latest is None else latest.version + 1
    if latest is not None:
        # Phase 1 rows may contain old placeholder JSON; preserve rather than rewrite.
        try:
            previous = Contract.model_validate(latest.rules)
        except ValidationError:
            pass
        else:
            if contract_digest(previous) == digest:
                return {
                    "contract_id": str(latest.id),
                    "dataset_id": str(dataset_id),
                    "version": latest.version,
                    "sha256": digest,
                    "created": False,
                }
    ident = uuid4()
    conn.execute(
        insert(ContractVersion).values(
            id=ident, dataset_id=dataset_id, version=version, rules=contract.model_dump(mode="json")
        )
    )
    audit(
        conn,
        workspace,
        "contract_published",
        "contract_version",
        ident,
        {"version": version, "sha256": digest},
        actor=actor,
    )
    return {
        "contract_id": str(ident),
        "dataset_id": str(dataset_id),
        "version": version,
        "sha256": digest,
        "created": True,
    }


def load_staging(conn: Connection, submission_id: UUID) -> tuple[MappingSpec, list[NormalizedRow]]:
    batch = (
        conn.execute(
            select(IngestionBatch.__table__).where(IngestionBatch.submission_id == submission_id)
        )
        .mappings()
        .one_or_none()
    )
    if batch is None:
        raise IngestionError("not_normalized", "Submission has no normalized batch")
    try:
        mapping = MappingSpec.model_validate(batch["mapping"])
    except ValidationError:
        raise IngestionError("invalid_staging", "Stored column mapping is invalid") from None
    targets = {column.target: column for column in mapping.columns}
    if batch["row_count"] > MAX_ROWS or batch["row_count"] * len(targets) > MAX_CELLS:
        raise IngestionError("invalid_staging", "Stored batch exceeds ingestion limits")
    records = conn.execute(
        select(NormalizedRecord.source_row, NormalizedRecord.data, NormalizedRecord.findings)
        .where(NormalizedRecord.submission_id == submission_id)
        .order_by(NormalizedRecord.source_row)
        .limit(MAX_ROWS + 1)
    )
    rows: list[NormalizedRow] = []
    for record in records:
        data, findings = record.data, record.findings
        if set(data) != set(targets) or any(
            value is not None and type(value) not in (str, int, bool) for value in data.values()
        ):
            raise IngestionError("invalid_staging", "Stored row does not match its mapping")
        errors: dict[str, str] = {}
        for item in findings:
            if (
                not isinstance(item, dict)
                or set(item) != {"field", "code"}
                or not isinstance(item["field"], str)
                or item["field"] not in targets
                or not isinstance(item["code"], str)
                or item["code"] not in NORMALIZATION_CODES
                or item["field"] in errors
                or data[item["field"]] is not None
            ):
                raise IngestionError("invalid_staging", "Stored conversion finding is invalid")
            errors[item["field"]] = item["code"]
        if any(
            value is None and not targets[name].nullable and name not in errors
            for name, value in data.items()
        ):
            raise IngestionError(
                "invalid_staging", "Required staged value has no conversion finding"
            )
        rows.append(
            NormalizedRow(
                record.source_row,
                data,
                tuple(ConversionFinding(name, code) for name, code in errors.items()),
            )
        )
        if len(rows) > batch["row_count"]:
            raise IngestionError("invalid_staging", "Stored row count differs from batch")
    if (
        len(rows) != batch["row_count"]
        or sum(bool(row.findings) for row in rows) != batch["invalid_rows"]
        or sum(len(row.findings) for row in rows) != batch["issue_count"]
    ):
        raise IngestionError("invalid_staging", "Stored row or finding count differs from batch")
    return mapping, rows


def validate_submission(
    conn: Connection, submission_id: UUID, contract_id: UUID, *, actor: str = "local-cli"
) -> UUID:
    # One transaction owns the submission state and all validation evidence.
    submission = conn.execute(
        select(
            Submission.dataset_id,
            Submission.status,
            Supplier.workspace_id,
            Submission.feed_mode,
            Submission.sha256,
        )
        .join(Dataset, Dataset.id == Submission.dataset_id)
        .join(Supplier, Supplier.id == Dataset.supplier_id)
        .where(Submission.id == submission_id)
        .with_for_update(of=Submission)
    ).one_or_none()
    if submission is None:
        raise IngestionError("unknown_submission", "Submission does not exist")
    if submission.status not in {"received", "blocked", "review", "ready", "failed"}:
        raise IngestionError(
            "invalid_submission_state", "Submission cannot be validated in its state"
        )
    decision = conn.execute(
        select(Approval.id)
        .join(ValidationRun, ValidationRun.id == Approval.validation_run_id)
        .where(ValidationRun.submission_id == submission_id)
        .limit(1)
    ).first()
    if decision is not None:
        raise IngestionError("decision_exists", "Submission already has an approval decision")
    document = conn.execute(
        select(ContractVersion.rules).where(
            ContractVersion.id == contract_id, ContractVersion.dataset_id == submission.dataset_id
        )
    ).scalar_one_or_none()
    if document is None:
        raise IngestionError("unknown_contract", "Contract does not exist for submission dataset")
    try:
        contract = Contract.model_validate(document)
    except ValidationError:
        raise IngestionError(
            "invalid_contract", "Stored contract uses an unsupported format"
        ) from None
    mapping, rows = load_staging(conn, submission_id)
    result = validate(contract, {item.target: item.kind for item in mapping.columns}, rows)
    run_id = uuid4()
    conn.execute(
        insert(ValidationRun).values(
            id=run_id,
            dataset_id=submission.dataset_id,
            submission_id=submission_id,
            contract_version_id=contract_id,
            status="succeeded",
            outcome=result.outcome,
            row_count=result.row_count,
            finished_at=func.now(),
        )
    )
    conn.execute(
        insert(ValidationSummary).values(
            validation_run_id=run_id,
            engine_version=ENGINE_VERSION,
            contract_sha256=contract_digest(contract),
            staging_sha256=staging_digest(
                mapping, rows, feed_mode=submission.feed_mode, source_sha256=submission.sha256
            ),
            error_count=result.counts["error"],
            warning_count=result.counts["warning"],
            info_count=result.counts["info"],
            stored_issue_count=len(result.findings),
        )
    )
    for offset in range(0, len(result.findings), 500):
        conn.execute(
            insert(Issue),
            [
                {
                    "id": uuid4(),
                    "validation_run_id": run_id,
                    "severity": finding.severity,
                    "code": finding.code,
                    "row_number": finding.source_row,
                    "field": finding.field,
                    "message": finding.message,
                    "details": {
                        "ordinal": index,
                        "rule_id": finding.rule_id,
                        "conversion_code": finding.conversion_code,
                    },
                }
                for index, finding in enumerate(
                    result.findings[offset : offset + 500], start=offset
                )
            ],
        )
    conn.execute(
        update(Submission)
        .where(Submission.id == submission_id)
        .values(status=STATUS_BY_OUTCOME[result.outcome], latest_validation_run_id=run_id)
    )
    audit(
        conn,
        submission.workspace_id,
        "validated",
        "validation_run",
        run_id,
        {"outcome": result.outcome, "contract_id": str(contract_id), "counts": result.counts},
        actor=actor,
    )
    return run_id


def validation_report(
    conn: Connection, run_id: UUID, *, limit: int | None = None, offset: int = 0
) -> dict[str, Any]:
    summary = (
        conn.execute(
            select(
                ValidationSummary.__table__,
                ValidationRun.dataset_id,
                ValidationRun.submission_id,
                ValidationRun.status,
                ValidationRun.outcome,
                ValidationRun.row_count,
                ValidationRun.contract_version_id,
                ContractVersion.version,
            )
            .join(ValidationRun, ValidationRun.id == ValidationSummary.validation_run_id)
            .join(ContractVersion, ContractVersion.id == ValidationRun.contract_version_id)
            .where(ValidationSummary.validation_run_id == run_id)
        )
        .mappings()
        .one_or_none()
    )
    if summary is None:
        raise IngestionError("unknown_validation", "Validation report does not exist")
    count = summary["error_count"] + summary["warning_count"] + summary["info_count"]
    query = (
        select(
            Issue.severity, Issue.code, Issue.row_number, Issue.field, Issue.message, Issue.details
        )
        .where(Issue.validation_run_id == run_id)
        .order_by(Issue.details["ordinal"].as_integer(), Issue.id)
    )
    if limit is not None:
        stored = conn.scalar(
            select(func.count()).select_from(Issue).where(Issue.validation_run_id == run_id)
        )
        rows = conn.execute(query.limit(limit).offset(offset)).all()
    else:
        rows = conn.execute(query).all()
        stored = len(rows)
    if stored != summary["stored_issue_count"]:
        raise IngestionError("invalid_report", "Stored finding count differs from summary")
    findings = [
        {
            "severity": row.severity,
            "code": row.code,
            "source_row": row.row_number,
            "field": row.field,
            "message": row.message,
            "rule_id": row.details.get("rule_id"),
            "conversion_code": row.details.get("conversion_code"),
        }
        for row in rows
    ]
    return {
        "validation_run_id": str(run_id),
        "dataset_id": str(summary["dataset_id"]),
        "submission_id": str(summary["submission_id"]),
        "contract_id": str(summary["contract_version_id"]),
        "contract_version": summary["version"],
        "contract_sha256": summary["contract_sha256"],
        "engine_version": summary["engine_version"],
        "status": summary["status"],
        "outcome": summary["outcome"],
        "rows": summary["row_count"],
        "counts": {
            "error": summary["error_count"],
            "warning": summary["warning_count"],
            "info": summary["info_count"],
        },
        "issue_count": count,
        "stored_issue_count": summary["stored_issue_count"],
        "omitted_issue_count": count - summary["stored_issue_count"],
        "findings": findings,
        **(
            {
                "next_offset": offset + limit
                if offset + limit < summary["stored_issue_count"]
                else None
            }
            if limit is not None
            else {}
        ),
    }
