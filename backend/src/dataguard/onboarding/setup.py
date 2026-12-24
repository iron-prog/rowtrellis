"""Atomic dataset setup and progress derived from existing business records."""

import re
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import RowMapping

from dataguard.auth.service import AccessError, safe_name
from dataguard.http.scope import Scope
from dataguard.models import (
    ComparisonRun,
    ContractVersion,
    Dataset,
    DatasetHead,
    Snapshot,
    Submission,
    Supplier,
    ValidationRun,
)
from dataguard.validation.contract import Contract
from dataguard.validation.service import audit, publish_contract

Template = Literal["custom", "inventory"]


def inventory_contract() -> Contract:
    # Explicit opt-in starter only; the customer reviews/customizes rules.
    # Keep in sync with examples/inventory-contract.json (checked in tests).
    return Contract.model_validate(
        {
            "schema_version": 1,
            "fields": [
                {"name": "sku", "kind": "string"},
                {"name": "price", "kind": "decimal"},
                {"name": "stock", "kind": "integer"},
                {"name": "updated", "kind": "date"},
            ],
            "primary_key": ["sku"],
            "rules": [
                {"id": "sku-length", "kind": "length", "field": "sku", "minimum": 6, "maximum": 10},
                {"id": "nonnegative-price", "kind": "range", "field": "price", "minimum": "0.00"},
                {"id": "nonnegative-stock", "kind": "range", "field": "stock", "minimum": 0},
                {
                    "id": "high-stock",
                    "kind": "range",
                    "field": "stock",
                    "maximum": 100,
                    "severity": "warning",
                },
            ],
        }
    )


def setup_dataset(
    access: Scope, supplier_name: str, name: str, slug: str, template: Template
) -> dict[str, Any]:
    conn, workspace = access.conn, access.workspace_id
    supplier_name, name = safe_name(supplier_name), safe_name(name)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,99}", slug) or template not in (
        "custom",
        "inventory",
    ):
        raise AccessError(422, "invalid_setup", "Use a valid dataset slug and template")
    contract = inventory_contract() if template == "inventory" else None
    # Reuse only the exact supplier name in this workspace. Never attach to a
    # different workspace or overwrite an existing dataset/contract.
    supplier = conn.execute(
        insert(Supplier)
        .values(id=uuid4(), workspace_id=workspace, name=supplier_name)
        .on_conflict_do_nothing(index_elements=[Supplier.workspace_id, Supplier.name])
        .returning(Supplier.id)
    ).scalar_one_or_none()
    if supplier is None:
        supplier = conn.scalar(
            select(Supplier.id).where(
                Supplier.workspace_id == workspace, Supplier.name == supplier_name
            )
        )
        if supplier is None:
            raise AccessError(409, "name_conflict", "Supplier changed; refresh and retry")
    else:
        audit(
            conn,
            workspace,
            "supplier_created",
            "supplier",
            supplier,
            {},
            actor=access.principal.actor,
        )
    ident = conn.execute(
        insert(Dataset)
        .values(id=uuid4(), supplier_id=supplier, name=name, slug=slug)
        .on_conflict_do_nothing(index_elements=[Dataset.supplier_id, Dataset.slug])
        .returning(Dataset.id)
    ).scalar_one_or_none()
    if ident is None:
        raise AccessError(
            409, "name_conflict", "Dataset already exists; open it instead of creating another"
        )
    audit(conn, workspace, "dataset_created", "dataset", ident, {}, actor=access.principal.actor)
    published = (
        publish_contract(conn, ident, contract, actor=access.principal.actor) if contract else None
    )
    return {
        "dataset_id": str(ident),
        "supplier_id": str(supplier),
        "contract_id": published["contract_id"] if published else None,
    }


def progress(access: Scope, dataset: UUID | None) -> dict[str, Any]:
    conn = access.conn
    if dataset is not None:
        access.require("dataset", dataset)
    else:
        dataset = conn.scalar(
            select(Dataset.id)
            .where(Dataset.id.in_(access.datasets))
            .order_by(Dataset.created_at, Dataset.id)
            .limit(1)
        )
    if dataset is None:
        return {
            "dataset": None,
            "contract_published": False,
            "submission": None,
            "validation_completed": False,
            "comparison_completed": False,
            "accepted_snapshot_id": None,
        }
    row = (
        conn.execute(
            select(
                Dataset.id.label("dataset_id"), Dataset.name, Supplier.name.label("supplier_name")
            )
            .join(Supplier, Supplier.id == Dataset.supplier_id)
            .where(Dataset.id == dataset)
        )
        .mappings()
        .one()
    )
    contract_rules = conn.scalar(
        select(ContractVersion.rules)
        .where(ContractVersion.dataset_id == dataset)
        .order_by(ContractVersion.version.desc())
        .limit(1)
    )
    published = False
    if contract_rules is not None:
        try:
            Contract.model_validate(contract_rules)
        except ValidationError:
            pass  # Legacy placeholder contract does not count as usable.
        else:
            published = True
    # Use one coherent submission/validation lineage. Once a modern accepted
    # head exists, use its evidence rather than reset progress for a new upload.
    head = conn.execute(
        select(Snapshot.id, Snapshot.validation_run_id, Snapshot.comparison_id)
        .join(DatasetHead, DatasetHead.snapshot_id == Snapshot.id)
        .where(DatasetHead.dataset_id == dataset)
    ).one_or_none()
    sub: RowMapping | None
    if head:
        sub = (
            conn.execute(
                select(
                    Submission.id.label("submission_id"),
                    Submission.status,
                    ValidationRun.id.label("run_id"),
                )
                .join(ValidationRun, ValidationRun.submission_id == Submission.id)
                .where(ValidationRun.id == head.validation_run_id)
            )
            .mappings()
            .one()
        )
        validation = True
        compared = head.comparison_id is not None
    else:
        sub = (
            conn.execute(
                select(
                    Submission.id.label("submission_id"),
                    Submission.status,
                    Submission.latest_validation_run_id.label("run_id"),
                )
                .where(Submission.dataset_id == dataset)
                .order_by(Submission.created_at.desc(), Submission.id.desc())
                .limit(1)
            )
            .mappings()
            .one_or_none()
        )
        run_id = sub["run_id"] if sub else None
        validation = (
            run_id is not None
            and conn.scalar(select(ValidationRun.status).where(ValidationRun.id == run_id))
            == "succeeded"
        )
        compared = (
            validation
            and conn.scalar(
                select(ComparisonRun.id).where(ComparisonRun.validation_run_id == run_id).limit(1)
            )
            is not None
        )
    return {
        "dataset": dict(row),
        "contract_published": published,
        "submission": {"submission_id": sub["submission_id"], "status": sub["status"]}
        if sub
        else None,
        "validation_completed": validation,
        "comparison_completed": compared,
        "accepted_snapshot_id": head.id if head else None,
    }
