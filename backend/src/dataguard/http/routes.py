"""Versioned REST routes, with all domain operations behind scoped transactions."""

import base64
import binascii
import hashlib
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import Connection, Engine, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.sql import Select

from dataguard.approval.export import snapshot_export
from dataguard.approval.history import (
    current_snapshot,
    review_queue,
    snapshot_history,
    snapshot_report,
)
from dataguard.approval.service import decide, decision_report
from dataguard.auth.service import (
    AccessError,
    Role,
    authenticate,
    change_password,
    login,
    revoke,
    safe_name,
    set_member,
    unauthorized,
)
from dataguard.comparison.service import comparison_report, create_comparison
from dataguard.config import Settings
from dataguard.http.guard import LoginGate
from dataguard.http.scope import Token, authorized
from dataguard.ingestion.parsers import parse_file, read_bounded, xlsx_sheet_names
from dataguard.ingestion.service import ingest_bytes, report
from dataguard.ingestion.types import (
    MAX_FILE_BYTES,
    MAX_MAPPING_BYTES,
    FeedMode,
    IngestionError,
    MappingSpec,
)
from dataguard.jobs.queue import cancel, enqueue, get_job, job_columns, summary
from dataguard.jobs.scheduler import save_schedule, schedule_columns
from dataguard.jobs.types import IngestTask, JobRequest, JobStatus, ScheduleRequest, UploadTask
from dataguard.models import (
    Account,
    Approval,
    AuditEvent,
    ComparisonRun,
    ContractVersion,
    Dataset,
    JobSchedule,
    ProcessingJob,
    Snapshot,
    Submission,
    Supplier,
    ValidationRun,
    Workspace,
    WorkspaceMember,
)
from dataguard.onboarding.invitations import (
    activate,
    invitation_columns,
    issue,
    revoke_invitation,
)
from dataguard.onboarding.setup import Template, progress, setup_dataset
from dataguard.operations.quota import reserve_source, usage
from dataguard.validation.contract import MAX_CONTRACT_BYTES, Contract
from dataguard.validation.service import (
    audit,
    publish_contract,
    validate_submission,
    validation_report,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100_000)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=128)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Payload):
    username: str = Field(min_length=1, max_length=64)
    password: Password


class PasswordChange(Payload):
    old_password: Password
    new_password: Password


class ActivateInput(Payload):
    activation_code: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    password: Password


class InviteInput(Payload):
    username: str = Field(min_length=3, max_length=64)
    display_name: str = Field(min_length=1, max_length=160)
    role: Role
    expires_hours: int = Field(default=48, ge=1, le=168)


class SetupInput(Payload):
    supplier_name: str = Field(min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=160)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,99}$")
    template: Template


class RoleInput(Payload):
    role: Role


class SupplierInput(Payload):
    name: str = Field(min_length=1, max_length=160)


class DatasetInput(SupplierInput):
    supplier_id: UUID
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,99}$")


class FileInput(Payload):
    filename: str = Field(min_length=1, max_length=255)
    file_base64: str = Field(min_length=1, max_length=4 * ((MAX_FILE_BYTES + 2) // 3))


class Preview(FileInput):
    sheet: str | None = Field(default=None, min_length=1, max_length=31)


class Upload(FileInput):
    feed_mode: FeedMode
    mapping: MappingSpec


class Validate(Payload):
    contract_id: UUID


class Compare(Payload):
    snapshot_id: UUID | None = None
    reference_id: UUID | None = None


class Approve(Payload):
    note: str | None = Field(default=None, max_length=2000)
    acknowledge_warnings: bool = False


class Reject(Payload):
    note: str = Field(min_length=1, max_length=2000)


def page(conn: Connection, query: Select[Any], limit: int, offset: int) -> dict[str, Any]:
    rows = conn.execute(query.limit(limit + 1).offset(offset)).mappings().all()
    return {
        "items": [dict(row) for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def workspaces(conn: Connection, account_id: UUID) -> Select[Any]:
    return (
        select(
            Workspace.id.label("workspace_id"), Workspace.slug, Workspace.name, WorkspaceMember.role
        )
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.account_id == account_id)
        .order_by(Workspace.slug, Workspace.id)
    )


def submission_columns() -> Select[Any]:
    return select(
        Submission.id.label("submission_id"),
        Submission.dataset_id,
        Submission.original_name,
        Submission.sha256,
        Submission.byte_size,
        Submission.feed_mode,
        Submission.status,
        Submission.latest_validation_run_id,
        Submission.created_at,
    )


def decode_upload(body: FileInput) -> bytes:
    safe_name(body.filename, maximum=255)
    if (
        "/" in body.filename
        or "\\" in body.filename
        or Path(body.filename).suffix.lower() not in (".csv", ".xlsx")
    ):
        raise AccessError(422, "invalid_filename", "Provide a CSV or XLSX filename, not a path")
    try:
        decoded = base64.b64decode(body.file_base64, validate=True)
    except (binascii.Error, ValueError):
        raise AccessError(422, "invalid_base64", "Upload requires valid base64 bytes") from None
    if not decoded:
        raise AccessError(422, "empty_file", "Upload is empty")
    if len(decoded) > MAX_FILE_BYTES:
        raise AccessError(413, "file_too_large", "Upload exceeds the file-size limit")
    return decoded


def require_async_in_production(settings: Settings) -> None:
    if settings.mode == "production":
        raise AccessError(409, "async_required", "Use the durable jobs endpoint for this action")


def router(engine: Engine, settings: Settings) -> APIRouter:
    api = APIRouter(prefix="/v1")
    scoped = "/workspaces/{workspace_id}"
    gate = LoginGate(settings.login_attempts_per_minute)

    @api.post("/auth/login", tags=["authentication"])
    def sign_in(body: Login) -> dict[str, Any]:
        with gate.attempt(), engine.begin() as conn:
            result = login(
                conn, body.username, body.password.get_secret_value(), settings.session_ttl_minutes
            )
        # Failed attempt counters must commit before the generic denial.
        if result is None:
            raise unauthorized()
        return result

    @api.post("/auth/activate", status_code=201, tags=["authentication"])
    def activate_account(body: ActivateInput) -> dict[str, Any]:
        with gate.attempt(), engine.begin() as conn:
            return activate(
                conn, body.activation_code.get_secret_value(), body.password.get_secret_value()
            )

    @api.get("/auth/me", tags=["authentication"])
    def me(token: Token) -> dict[str, Any]:
        with engine.begin() as conn:
            principal = authenticate(conn, token)
            return {
                "account_id": str(principal.account_id),
                "username": principal.username,
                "display_name": principal.display_name,
            }

    @api.post("/auth/logout", status_code=204, tags=["authentication"])
    def sign_out(token: Token) -> Response:
        with engine.begin() as conn:
            revoke(conn, authenticate(conn, token, exclusive=True), all_sessions=False)
        return Response(status_code=204)

    @api.post("/auth/logout-all", status_code=204, tags=["authentication"])
    def sign_out_all(token: Token) -> Response:
        with engine.begin() as conn:
            revoke(conn, authenticate(conn, token, exclusive=True), all_sessions=True)
        return Response(status_code=204)

    @api.post("/auth/password", status_code=204, tags=["authentication"])
    def password(body: PasswordChange, token: Token) -> Response:
        with gate.attempt(), engine.begin() as conn:
            principal = authenticate(conn, token, exclusive=True)
            changed = change_password(
                conn,
                principal,
                body.old_password.get_secret_value(),
                body.new_password.get_secret_value(),
            )
        if not changed:
            raise unauthorized()
        return Response(status_code=204)

    @api.get("/workspaces", tags=["workspaces"])
    def list_workspaces(token: Token, limit: Limit = 50, offset: Offset = 0) -> dict[str, Any]:
        with engine.begin() as conn:
            principal = authenticate(conn, token)
            return page(conn, workspaces(conn, principal.account_id), limit, offset)

    @api.get(scoped, tags=["workspaces"])
    def get_workspace(workspace_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            item = (
                access.conn.execute(
                    workspaces(access.conn, access.principal.account_id).where(
                        Workspace.id == workspace_id
                    )
                )
                .mappings()
                .one()
            )
            return dict(item)

    @api.get(scoped + "/usage", tags=["workspaces"])
    def workspace_usage(workspace_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            return usage(access.conn, workspace_id, settings)

    @api.get(scoped + "/onboarding", tags=["onboarding"])
    def onboarding(
        workspace_id: UUID, token: Token, dataset_id: UUID | None = None
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            return progress(access, dataset_id)

    @api.post(scoped + "/onboarding/datasets", status_code=201, tags=["onboarding"])
    def guided_dataset(workspace_id: UUID, body: SetupInput, token: Token) -> dict[str, Any]:
        with authorized(
            engine, token, workspace_id, "manage", membership_change=True, quota=settings
        ) as access:
            return setup_dataset(access, body.supplier_name, body.name, body.slug, body.template)

    @api.get(scoped + "/invitations", tags=["onboarding"])
    def invitations(
        workspace_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage") as access:
            return page(access.conn, invitation_columns(workspace_id), limit, offset)

    @api.post(scoped + "/invitations", status_code=201, tags=["onboarding"])
    def invite_member(workspace_id: UUID, body: InviteInput, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage", membership_change=True) as access:
            return issue(
                access.conn,
                workspace_id,
                body.username,
                body.display_name,
                body.role,
                body.expires_hours,
                issuer=access.principal.account_id,
            )

    @api.delete(scoped + "/invitations/{invitation_id}", status_code=204, tags=["onboarding"])
    def cancel_invitation(workspace_id: UUID, invitation_id: UUID, token: Token) -> Response:
        with authorized(engine, token, workspace_id, "manage", membership_change=True) as access:
            revoke_invitation(access.conn, workspace_id, invitation_id, access.principal.actor)
        return Response(status_code=204)

    @api.get(scoped + "/overview", tags=["dashboard"])
    def overview(workspace_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            conn = access.conn
            totals = (
                conn.execute(
                    select(
                        select(func.count())
                        .select_from(Supplier)
                        .where(Supplier.workspace_id == workspace_id)
                        .scalar_subquery()
                        .label("suppliers"),
                        select(func.count())
                        .select_from(Dataset)
                        .where(Dataset.id.in_(access.datasets))
                        .scalar_subquery()
                        .label("datasets"),
                        select(func.count())
                        .select_from(Snapshot)
                        .where(Snapshot.dataset_id.in_(access.datasets))
                        .scalar_subquery()
                        .label("snapshots"),
                    )
                )
                .mappings()
                .one()
            )
            counts = dict(
                conn.execute(
                    select(Submission.status, func.count())
                    .where(Submission.dataset_id.in_(access.datasets))
                    .group_by(Submission.status)
                )
                .tuples()
                .all()
            )
            recent = (
                conn.execute(
                    submission_columns()
                    .add_columns(Dataset.name.label("dataset_name"))
                    .join(Dataset, Dataset.id == Submission.dataset_id)
                    .where(Submission.dataset_id.in_(access.datasets))
                    .order_by(Submission.created_at.desc(), Submission.id.desc())
                    .limit(10)
                )
                .mappings()
                .all()
            )
            return {
                **dict(totals),
                "submission_counts": counts,
                "submissions": sum(counts.values()),
                "recent": [dict(row) for row in recent],
            }

    @api.get(scoped + "/members", tags=["members"])
    def list_members(
        workspace_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage") as access:
            query = (
                select(
                    Account.id.label("account_id"),
                    Account.username,
                    Account.display_name,
                    Account.active,
                    WorkspaceMember.role,
                )
                .join(WorkspaceMember, WorkspaceMember.account_id == Account.id)
                .where(WorkspaceMember.workspace_id == workspace_id)
                .order_by(Account.username, Account.id)
            )
            return page(access.conn, query, limit, offset)

    @api.put(scoped + "/members/{account_id}", tags=["members"])
    def put_member(
        workspace_id: UUID, account_id: UUID, body: RoleInput, token: Token
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage", membership_change=True) as access:
            return set_member(
                access.conn, workspace_id, account_id, body.role, actor=access.principal.actor
            )

    @api.delete(scoped + "/members/{account_id}", status_code=204, tags=["members"])
    def remove_member(workspace_id: UUID, account_id: UUID, token: Token) -> Response:
        with authorized(engine, token, workspace_id, "manage", membership_change=True) as access:
            set_member(access.conn, workspace_id, account_id, None, actor=access.principal.actor)
        return Response(status_code=204)

    @api.get(scoped + "/suppliers", tags=["suppliers"])
    def suppliers(
        workspace_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            query = (
                select(Supplier.id.label("supplier_id"), Supplier.name, Supplier.created_at)
                .where(Supplier.workspace_id == workspace_id)
                .order_by(Supplier.name, Supplier.id)
            )
            return page(access.conn, query, limit, offset)

    @api.post(scoped + "/suppliers", status_code=201, tags=["suppliers"])
    def add_supplier(workspace_id: UUID, body: SupplierInput, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage", quota=settings) as access:
            ident = uuid4()
            name = safe_name(body.name)
            created = access.conn.execute(
                insert(Supplier)
                .values(id=ident, workspace_id=workspace_id, name=name)
                .on_conflict_do_nothing(index_elements=[Supplier.workspace_id, Supplier.name])
                .returning(Supplier.id)
            ).scalar_one_or_none()
            if created is None:
                raise AccessError(409, "name_conflict", "Supplier already exists")
            audit(
                access.conn,
                workspace_id,
                "supplier_created",
                "supplier",
                ident,
                {},
                actor=access.principal.actor,
            )
            return {"supplier_id": str(ident), "workspace_id": str(workspace_id), "name": name}

    @api.get(scoped + "/suppliers/{supplier_id}", tags=["suppliers"])
    def get_supplier(workspace_id: UUID, supplier_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require_supplier(supplier_id)
            row = (
                access.conn.execute(
                    select(
                        Supplier.id.label("supplier_id"), Supplier.name, Supplier.created_at
                    ).where(Supplier.id == supplier_id)
                )
                .mappings()
                .one()
            )
            return dict(row)

    @api.get(scoped + "/datasets", tags=["datasets"])
    def datasets(
        workspace_id: UUID,
        token: Token,
        supplier_id: UUID | None = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            query = select(
                Dataset.id.label("dataset_id"),
                Dataset.supplier_id,
                Dataset.name,
                Dataset.slug,
                Dataset.created_at,
            ).where(Dataset.id.in_(access.datasets))
            if supplier_id is not None:
                access.require_supplier(supplier_id)
                query = query.where(Dataset.supplier_id == supplier_id)
            return page(
                access.conn, query.order_by(Dataset.created_at.desc(), Dataset.id), limit, offset
            )

    @api.post(scoped + "/datasets", status_code=201, tags=["datasets"])
    def add_dataset(workspace_id: UUID, body: DatasetInput, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage", quota=settings) as access:
            access.require_supplier(body.supplier_id)
            ident, name = uuid4(), safe_name(body.name)
            created = access.conn.execute(
                insert(Dataset)
                .values(id=ident, supplier_id=body.supplier_id, name=name, slug=body.slug)
                .on_conflict_do_nothing(index_elements=[Dataset.supplier_id, Dataset.slug])
                .returning(Dataset.id)
            ).scalar_one_or_none()
            if created is None:
                raise AccessError(409, "name_conflict", "Dataset slug already exists for supplier")
            audit(
                access.conn,
                workspace_id,
                "dataset_created",
                "dataset",
                ident,
                {},
                actor=access.principal.actor,
            )
            return {
                "dataset_id": str(ident),
                "supplier_id": str(body.supplier_id),
                "name": name,
                "slug": body.slug,
            }

    @api.get(scoped + "/datasets/{dataset_id}", tags=["datasets"])
    def get_dataset(workspace_id: UUID, dataset_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("dataset", dataset_id)
            return dict(
                access.conn.execute(
                    select(
                        Dataset.id.label("dataset_id"),
                        Dataset.supplier_id,
                        Dataset.name,
                        Dataset.slug,
                        Dataset.created_at,
                    ).where(Dataset.id == dataset_id)
                )
                .mappings()
                .one()
            )

    @api.get(scoped + "/datasets/{dataset_id}/contracts", tags=["contracts"])
    def contracts(
        workspace_id: UUID, dataset_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("dataset", dataset_id)
            query = (
                select(
                    ContractVersion.id.label("contract_id"),
                    ContractVersion.version,
                    ContractVersion.created_at,
                )
                .where(ContractVersion.dataset_id == dataset_id)
                .order_by(ContractVersion.version.desc())
            )
            return page(access.conn, query, limit, offset)

    @api.post(scoped + "/datasets/{dataset_id}/contracts", tags=["contracts"])
    def add_contract(
        workspace_id: UUID, dataset_id: UUID, body: Contract, token: Token
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage", quota=settings) as access:
            access.require("dataset", dataset_id)
            if len(body.model_dump_json().encode()) > MAX_CONTRACT_BYTES:
                raise AccessError(413, "contract_too_large", "Contract exceeds size limit")
            return publish_contract(access.conn, dataset_id, body, actor=access.principal.actor)

    @api.get(scoped + "/contracts/{contract_id}", tags=["contracts"])
    def get_contract(workspace_id: UUID, contract_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            dataset_id = access.require("contract", contract_id)
            row = (
                access.conn.execute(
                    select(
                        ContractVersion.version, ContractVersion.rules, ContractVersion.created_at
                    ).where(ContractVersion.id == contract_id)
                )
                .mappings()
                .one()
            )
            return {"contract_id": str(contract_id), "dataset_id": str(dataset_id), **dict(row)}

    @api.get(scoped + "/datasets/{dataset_id}/submissions", tags=["submissions"])
    def submissions(
        workspace_id: UUID, dataset_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("dataset", dataset_id)
            query = (
                submission_columns()
                .where(Submission.dataset_id == dataset_id)
                .order_by(Submission.created_at.desc(), Submission.id)
            )
            return page(access.conn, query, limit, offset)

    @api.post(scoped + "/datasets/{dataset_id}/preview", tags=["submissions"])
    def preview(
        workspace_id: UUID, dataset_id: UUID, body: Preview, token: Token
    ) -> dict[str, Any]:
        # Read-only inspection: no staging, original storage, or audit mutation.
        with authorized(engine, token, workspace_id, "write") as access:
            access.require("dataset", dataset_id)
            data = decode_upload(body)
            suffix = Path(body.filename).suffix.lower()
            sheets = xlsx_sheet_names(data) if suffix == ".xlsx" else []
            if suffix == ".xlsx" and body.sheet is None and len(sheets) > 1:
                return {
                    "format": "xlsx",
                    "sheets": sheets,
                    "sheet": None,
                    "headers": [],
                    "rows": None,
                    "blank_rows": None,
                }
            selected = (
                body.sheet if body.sheet is not None else (sheets[0] if len(sheets) == 1 else None)
            )
            table = parse_file(data, suffix, selected)
            return {
                "format": table.format,
                "sheets": sheets,
                "sheet": table.sheet,
                "headers": list(table.headers),
                "rows": len(table.rows),
                "blank_rows": table.blank_rows,
            }

    @api.post(scoped + "/datasets/{dataset_id}/submissions", status_code=201, tags=["submissions"])
    def upload(workspace_id: UUID, dataset_id: UUID, body: Upload, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "write", quota=settings) as access:
            access.require("dataset", dataset_id)
            require_async_in_production(settings)
            if len(body.mapping.model_dump_json().encode()) > MAX_MAPPING_BYTES:
                raise AccessError(413, "mapping_too_large", "Mapping exceeds size limit")
            data = decode_upload(body)
            before = usage(access.conn, workspace_id, settings)
            reserve_source(before, len(data))
            ident = ingest_bytes(
                access.conn,
                dataset_id=dataset_id,
                filename=body.filename,
                data=data,
                mapping=body.mapping,
                feed_mode=body.feed_mode,
                storage_root=settings.storage_dir,
                actor=access.principal.actor,
                quota_before=before,
            )
            return report(access.conn, ident, limit=100)

    @api.get(scoped + "/submissions/{submission_id}", tags=["submissions"])
    def get_submission(workspace_id: UUID, submission_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("submission", submission_id)
            return dict(
                access.conn.execute(submission_columns().where(Submission.id == submission_id))
                .mappings()
                .one()
            )

    @api.get(scoped + "/submissions/{submission_id}/report", tags=["submissions"])
    def normalization(
        workspace_id: UUID,
        submission_id: UUID,
        token: Token,
        include_values: bool = False,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("submission", submission_id)
            return report(
                access.conn,
                submission_id,
                include_values=include_values,
                limit=limit,
                offset=offset,
            )

    @api.get(
        scoped + "/submissions/{submission_id}/original",
        tags=["submissions"],
        response_class=Response,
    )
    def original(workspace_id: UUID, submission_id: UUID, token: Token) -> Response:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("submission", submission_id)
            row = access.conn.execute(
                select(
                    Submission.original_name,
                    Submission.storage_key,
                    Submission.sha256,
                    Submission.byte_size,
                ).where(Submission.id == submission_id)
            ).one()
            expected = f"sha256/{row.sha256[:2]}/{row.sha256[2:]}"
            path = settings.storage_dir / expected
            if row.storage_key != expected or path.is_symlink() or row.byte_size > MAX_FILE_BYTES:
                raise AccessError(409, "invalid_original", "Original storage metadata is invalid")
            try:
                data = read_bounded(path)
            except IngestionError:
                raise AccessError(409, "invalid_original", "Original file unavailable") from None
            if len(data) != row.byte_size or hashlib.sha256(data).hexdigest() != row.sha256:
                raise AccessError(409, "invalid_original", "Original checksum does not match")
            filename = quote(row.original_name, safe="", errors="replace")
            return Response(
                content=data,
                media_type="application/octet-stream",
                headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
            )

    @api.get(scoped + "/submissions/{submission_id}/validations", tags=["validations"])
    def validations(
        workspace_id: UUID, submission_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("submission", submission_id)
            query = (
                select(
                    ValidationRun.id.label("validation_run_id"),
                    ValidationRun.contract_version_id,
                    ValidationRun.status,
                    ValidationRun.outcome,
                    ValidationRun.row_count,
                    ValidationRun.created_at,
                )
                .where(ValidationRun.submission_id == submission_id)
                .order_by(ValidationRun.created_at.desc(), ValidationRun.id)
            )
            return page(access.conn, query, limit, offset)

    @api.post(
        scoped + "/submissions/{submission_id}/validations", status_code=201, tags=["validations"]
    )
    def validate(
        workspace_id: UUID, submission_id: UUID, body: Validate, token: Token
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "write", quota=settings) as access:
            dataset_id = access.require("submission", submission_id)
            access.require("contract", body.contract_id, dataset_id=dataset_id)
            require_async_in_production(settings)
            run = validate_submission(
                access.conn, submission_id, body.contract_id, actor=access.principal.actor
            )
            return validation_report(access.conn, run, limit=100)

    @api.get(scoped + "/validations/{run_id}", tags=["validations"])
    def get_validation(
        workspace_id: UUID, run_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("validation", run_id)
            return validation_report(access.conn, run_id, limit=limit, offset=offset)

    @api.get(scoped + "/validations/{run_id}/comparisons", tags=["comparisons"])
    def comparisons(
        workspace_id: UUID, run_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("validation", run_id)
            query = (
                select(
                    ComparisonRun.id.label("comparison_id"),
                    ComparisonRun.baseline_kind,
                    ComparisonRun.baseline_snapshot_id,
                    ComparisonRun.reference_comparison_id,
                    ComparisonRun.projection_outcome,
                    ComparisonRun.created_at,
                )
                .where(ComparisonRun.validation_run_id == run_id)
                .order_by(ComparisonRun.created_at.desc(), ComparisonRun.id)
            )
            return page(access.conn, query, limit, offset)

    @api.post(scoped + "/validations/{run_id}/comparisons", status_code=201, tags=["comparisons"])
    def comparison(workspace_id: UUID, run_id: UUID, body: Compare, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "write", quota=settings) as access:
            dataset_id = access.require("validation", run_id)
            if body.snapshot_id is not None:
                access.require("snapshot", body.snapshot_id, dataset_id=dataset_id)
            if body.reference_id is not None:
                access.require("comparison", body.reference_id, dataset_id=dataset_id)
            require_async_in_production(settings)
            ident = create_comparison(
                access.conn,
                run_id,
                snapshot_id=body.snapshot_id,
                reference_id=body.reference_id,
                actor=access.principal.actor,
            )
            return comparison_report(access.conn, ident, limit=100)

    @api.get(scoped + "/comparisons/{comparison_id}", tags=["comparisons"])
    def get_comparison(
        workspace_id: UUID,
        comparison_id: UUID,
        token: Token,
        include_values: bool = False,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("comparison", comparison_id)
            return comparison_report(
                access.conn,
                comparison_id,
                include_values=include_values,
                limit=limit,
                offset=offset,
            )

    @api.post(scoped + "/comparisons/{comparison_id}/approve", tags=["decisions"])
    def approve(
        workspace_id: UUID, comparison_id: UUID, body: Approve, token: Token
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "review", quota=settings) as access:
            access.require("comparison", comparison_id)
            require_async_in_production(settings)
            return decide(
                access.conn,
                decision="approved",
                actor=access.principal.actor,
                comparison_id=comparison_id,
                note=body.note,
                acknowledge_warnings=body.acknowledge_warnings,
            )

    @api.post(scoped + "/comparisons/{comparison_id}/reject", tags=["decisions"])
    def reject(
        workspace_id: UUID, comparison_id: UUID, body: Reject, token: Token
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "review") as access:
            access.require("comparison", comparison_id)
            return decide(
                access.conn,
                decision="rejected",
                actor=access.principal.actor,
                comparison_id=comparison_id,
                note=body.note,
            )

    @api.post(scoped + "/validations/{run_id}/reject", tags=["decisions"])
    def reject_run(workspace_id: UUID, run_id: UUID, body: Reject, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "review") as access:
            access.require("validation", run_id)
            return decide(
                access.conn,
                decision="rejected",
                actor=access.principal.actor,
                run_id=run_id,
                note=body.note,
            )

    @api.get(scoped + "/decisions/{decision_id}", tags=["decisions"])
    def get_decision(workspace_id: UUID, decision_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("decision", decision_id)
            return decision_report(access.conn, decision_id)

    @api.get(scoped + "/datasets/{dataset_id}/decisions", tags=["decisions"])
    def decisions(
        workspace_id: UUID, dataset_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("dataset", dataset_id)
            query = (
                select(
                    Approval.id.label("decision_id"),
                    Approval.decision,
                    Approval.actor,
                    Approval.comparison_id,
                    Approval.validation_run_id,
                    Approval.created_at,
                )
                .join(ValidationRun, ValidationRun.id == Approval.validation_run_id)
                .where(ValidationRun.dataset_id == dataset_id)
                .order_by(Approval.created_at.desc(), Approval.id)
            )
            return page(access.conn, query, limit, offset)

    @api.get(scoped + "/datasets/{dataset_id}/review-queue", tags=["decisions"])
    def pending(
        workspace_id: UUID, dataset_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("dataset", dataset_id)
            return review_queue(access.conn, dataset_id, limit=limit, offset=offset)

    @api.get(scoped + "/datasets/{dataset_id}/snapshots", tags=["snapshots"])
    def snapshots(
        workspace_id: UUID, dataset_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("dataset", dataset_id)
            return snapshot_history(access.conn, dataset_id, limit=limit, offset=offset)

    @api.get(scoped + "/datasets/{dataset_id}/head", tags=["snapshots"])
    def head(workspace_id: UUID, dataset_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("dataset", dataset_id)
            return current_snapshot(access.conn, dataset_id)

    @api.get(scoped + "/snapshots/{snapshot_id}", tags=["snapshots"])
    def snapshot(
        workspace_id: UUID,
        snapshot_id: UUID,
        token: Token,
        include_values: bool = False,
        limit: Limit = 50,
        after_key: Annotated[str | None, Query(max_length=64)] = None,
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("snapshot", snapshot_id)
            return snapshot_report(
                access.conn,
                snapshot_id,
                include_values=include_values,
                limit=limit,
                after_key=after_key,
            )

    @api.get(scoped + "/snapshots/{snapshot_id}/export", tags=["snapshots"])
    def export_snapshot(
        workspace_id: UUID,
        snapshot_id: UUID,
        token: Token,
        format: Literal["json", "csv"] = "json",
    ) -> Response:
        with authorized(engine, token, workspace_id, "read") as access:
            access.require("snapshot", snapshot_id)
            exported = snapshot_export(
                access.conn,
                snapshot_id,
                format,
                workspace_id=workspace_id,
                actor=access.principal.actor,
            )
            return Response(
                content=exported.content,
                media_type=exported.media_type,
                headers={
                    **exported.headers,
                    "Content-Disposition": f'attachment; filename="{exported.filename}"',
                },
            )

    @api.post(scoped + "/jobs", status_code=202, tags=["processing"])
    def submit_job(workspace_id: UUID, body: JobRequest, token: Token) -> dict[str, Any]:
        # Authorization and insertion are one transaction. The worker rechecks
        # live access before it executes the durable intent.
        with authorized(engine, token, workspace_id, "read") as access:
            task = body.task
            if isinstance(task, UploadTask):
                if access.role not in ("admin", "contributor"):
                    raise AccessError(403, "forbidden", "Workspace role cannot upload files")
                access.require("dataset", task.dataset_id)
                if len(task.mapping.model_dump_json().encode()) > MAX_MAPPING_BYTES:
                    raise AccessError(413, "mapping_too_large", "Mapping exceeds size limit")
                raw = decode_upload(FileInput(filename=task.filename, file_base64=task.file_base64))
                durable = IngestTask(
                    kind="ingest",
                    dataset_id=task.dataset_id,
                    filename=task.filename,
                    mapping=task.mapping,
                    feed_mode=task.feed_mode,
                    file_sha256=hashlib.sha256(raw).hexdigest(),
                )
                return enqueue(
                    access, settings, durable, body.request_id, run_at=body.run_at, upload_bytes=raw
                )
            return enqueue(access, settings, task, body.request_id, run_at=body.run_at)

    @api.get(scoped + "/jobs", tags=["processing"])
    def list_jobs(
        workspace_id: UUID,
        token: Token,
        status: JobStatus | None = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            query = job_columns().where(ProcessingJob.workspace_id == workspace_id)
            if status is not None:
                query = query.where(ProcessingJob.status == status)
            return page(
                access.conn,
                query.order_by(ProcessingJob.created_at.desc(), ProcessingJob.id.desc()),
                limit,
                offset,
            )

    @api.get(scoped + "/jobs/summary", tags=["processing"])
    def job_summary(workspace_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            return summary(access.conn, workspace_id)

    @api.get(scoped + "/jobs/{job_id}", tags=["processing"])
    def job_status(workspace_id: UUID, job_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            return get_job(access.conn, workspace_id, job_id)

    @api.post(scoped + "/jobs/{job_id}/cancel", tags=["processing"])
    def cancel_job(workspace_id: UUID, job_id: UUID, token: Token) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            return cancel(access, job_id)

    @api.get(scoped + "/schedules", tags=["processing"])
    def list_schedules(
        workspace_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "read") as access:
            return page(
                access.conn,
                schedule_columns()
                .where(JobSchedule.workspace_id == workspace_id)
                .order_by(JobSchedule.created_at.desc(), JobSchedule.id),
                limit,
                offset,
            )

    @api.put(scoped + "/datasets/{dataset_id}/schedule", tags=["processing"])
    def configure_schedule(
        workspace_id: UUID, dataset_id: UUID, body: ScheduleRequest, token: Token
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "manage") as access:
            return save_schedule(access, dataset_id, body)

    @api.get(scoped + "/audit", tags=["audit"])
    def audit_events(
        workspace_id: UUID, token: Token, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        with authorized(engine, token, workspace_id, "audit") as access:
            query = (
                select(
                    AuditEvent.id.label("event_id"),
                    AuditEvent.actor,
                    AuditEvent.action,
                    AuditEvent.entity_type,
                    AuditEvent.entity_id,
                    AuditEvent.details,
                    AuditEvent.created_at,
                )
                .where(AuditEvent.workspace_id == workspace_id)
                .order_by(AuditEvent.created_at.desc(), AuditEvent.id)
            )
            return page(access.conn, query, limit, offset)

    return api
