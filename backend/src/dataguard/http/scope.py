"""Deny-by-default request authorization and dataset ownership resolution."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import InstrumentedAttribute

from dataguard.auth.service import (
    AccessError,
    Principal,
    Role,
    authenticate,
    lock_workspace,
    member_role,
    unauthorized,
)
from dataguard.config import Settings
from dataguard.models import (
    Approval,
    ComparisonRun,
    ContractVersion,
    Dataset,
    Snapshot,
    Submission,
    Supplier,
    ValidationRun,
)
from dataguard.operations.quota import workspace_write

Permission = Literal["read", "write", "review", "manage", "audit"]
PERMISSION: dict[Permission, frozenset[str]] = {
    "read": frozenset({"admin", "contributor", "reviewer", "viewer"}),
    "write": frozenset({"admin", "contributor"}),
    "review": frozenset({"admin", "reviewer"}),
    "manage": frozenset({"admin"}),
    "audit": frozenset({"admin", "reviewer"}),
}
Resource = Literal[
    "dataset", "contract", "submission", "validation", "comparison", "snapshot", "decision"
]
RESOURCE_COLUMNS: dict[str, tuple[InstrumentedAttribute[UUID], InstrumentedAttribute[UUID]]] = {
    "dataset": (Dataset.id, Dataset.id),
    "contract": (ContractVersion.id, ContractVersion.dataset_id),
    "submission": (Submission.id, Submission.dataset_id),
    "validation": (ValidationRun.id, ValidationRun.dataset_id),
    "comparison": (ComparisonRun.id, ComparisonRun.dataset_id),
    "snapshot": (Snapshot.id, Snapshot.dataset_id),
}

bearer = HTTPBearer(auto_error=False, scheme_name="BearerSession")


def require_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized()
    return credentials.credentials


Token = Annotated[str, Depends(require_token)]


def not_found() -> AccessError:
    # An unknown ID and another workspace's ID produce the same response.
    return AccessError(404, "not_found", "Resource not found")


@dataclass(frozen=True)
class Scope:
    conn: Connection
    principal: Principal
    workspace_id: UUID
    role: Role

    @property
    def datasets(self) -> Any:
        return (
            select(Dataset.id)
            .join(Supplier, Supplier.id == Dataset.supplier_id)
            .where(Supplier.workspace_id == self.workspace_id)
        )

    def require_supplier(self, supplier_id: UUID) -> None:
        if (
            self.conn.scalar(
                select(Supplier.id).where(
                    Supplier.id == supplier_id, Supplier.workspace_id == self.workspace_id
                )
            )
            is None
        ):
            raise not_found()

    def require(self, kind: Resource, ident: UUID, *, dataset_id: UUID | None = None) -> UUID:
        if kind == "decision":
            query = (
                select(ValidationRun.dataset_id)
                .join(Approval, Approval.validation_run_id == ValidationRun.id)
                .where(Approval.id == ident, ValidationRun.dataset_id.in_(self.datasets))
            )
        else:
            id_column, dataset_column = RESOURCE_COLUMNS[kind]
            query = select(dataset_column).where(
                id_column == ident, dataset_column.in_(self.datasets)
            )
        actual = self.conn.scalar(query)
        if actual is None or (dataset_id is not None and actual != dataset_id):
            raise not_found()
        return actual


@contextmanager
def authorized(
    engine: Engine,
    token: str,
    workspace_id: UUID,
    permission: Permission,
    *,
    membership_change: bool = False,
    quota: Settings | None = None,
) -> Iterator[Scope]:
    # The domain operation and authorization use the SAME transaction; the
    # enclosing with block commits before the route returns its response.
    with engine.begin() as conn:
        principal = authenticate(conn, token)
        # Do not acquire locks on arbitrary workspaces a caller cannot access.
        if member_role(conn, workspace_id, principal.account_id) is None:
            raise not_found()
        lock_workspace(conn, workspace_id, exclusive=membership_change)
        # Re-read after acquiring the lock, including role changes that won a race.
        role = member_role(conn, workspace_id, principal.account_id)
        if role is None:
            raise not_found()
        if role not in PERMISSION[permission]:
            raise AccessError(403, "forbidden", "Workspace role does not permit this action")
        if quota is None:
            yield Scope(conn, principal, workspace_id, role)
        else:
            with workspace_write(conn, workspace_id, quota):
                yield Scope(conn, principal, workspace_id, role)
