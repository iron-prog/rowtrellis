"""Trusted local administrative CLI alongside the authenticated REST API."""

import argparse
import getpass
import json
import sys
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from dataguard.approval.history import (
    current_snapshot,
    review_queue,
    snapshot_history,
    snapshot_report,
)
from dataguard.approval.service import decide, decision_report
from dataguard.auth.service import (
    Role,
    bootstrap_workspace,
    create_account,
    reset_password,
    set_active,
    set_member,
)
from dataguard.comparison.service import comparison_report, create_comparison
from dataguard.config import Settings
from dataguard.db import build_engine, database_ready
from dataguard.ingestion.parsers import read_bounded
from dataguard.ingestion.service import ingest, init_dataset, report
from dataguard.ingestion.types import MAX_MAPPING_BYTES, FeedMode, IngestionError, MappingSpec
from dataguard.onboarding.invitations import provision_customer, reissue_initial, revoke_invitation
from dataguard.operations.quota import workspace_for, workspace_write
from dataguard.strict_json import loads_strict
from dataguard.validation.contract import MAX_CONTRACT_BYTES, parse_contract
from dataguard.validation.service import publish_contract, validate_submission, validation_report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dataguard",
        description="RowTrellis supplier ingestion, validation, comparison and approval",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("init-dataset", help="Create or retrieve a local dataset")
    for name in (
        "workspace-slug",
        "workspace-name",
        "supplier-name",
        "dataset-slug",
        "dataset-name",
    ):
        setup.add_argument(f"--{name}", required=True)
    upload = commands.add_parser("ingest", help="Preserve and normalize a local spreadsheet")
    upload.add_argument("--dataset-id", type=UUID, required=True)
    upload.add_argument("--file", type=Path, required=True)
    upload.add_argument("--mapping", type=Path, required=True)
    upload.add_argument("--feed-mode", choices=["full", "delta"], required=True)
    review = commands.add_parser("report", help="Inspect staged normalization findings")
    review.add_argument("--submission-id", type=UUID, required=True)
    review.add_argument(
        "--include-values", action="store_true", help="Include private staged values"
    )
    publish = commands.add_parser("publish-contract", help="Publish an immutable contract version")
    publish.add_argument("--dataset-id", type=UUID, required=True)
    publish.add_argument("--file", type=Path, required=True)
    execute = commands.add_parser("validate", help="Evaluate a normalized submission")
    execute.add_argument("--submission-id", type=UUID, required=True)
    execute.add_argument("--contract-id", type=UUID, required=True)
    result = commands.add_parser("validation-report", help="Retrieve a persisted validation report")
    result.add_argument("--run-id", type=UUID, required=True)
    diff = commands.add_parser(
        "compare", help="Compare a validated submission to a historical baseline"
    )
    diff.add_argument("--run-id", type=UUID, required=True)
    baseline = diff.add_mutually_exclusive_group()
    baseline.add_argument("--snapshot-id", type=UUID, help="Explicit accepted historical snapshot")
    baseline.add_argument(
        "--reference-id", type=UUID, help="Explicit unapproved comparison preview"
    )
    diff.add_argument(
        "--include-values", action="store_true", help="Include private before/after values"
    )
    history = commands.add_parser("comparison-report", help="Retrieve a persisted comparison")
    history.add_argument("--comparison-id", type=UUID, required=True)
    history.add_argument(
        "--include-values", action="store_true", help="Include private before/after values"
    )
    approve = commands.add_parser(
        "approve", help="Approve a reviewed comparison and promote a snapshot"
    )
    approve.add_argument("--comparison-id", type=UUID, required=True)
    approve.add_argument("--actor", required=True)
    approve.add_argument("--note")
    approve.add_argument("--acknowledge-warnings", action="store_true")
    reject = commands.add_parser("reject", help="Reject a submission with an explicit reason")
    target = reject.add_mutually_exclusive_group(required=True)
    target.add_argument("--comparison-id", type=UUID)
    target.add_argument("--run-id", type=UUID)
    reject.add_argument("--actor", required=True)
    reject.add_argument("--note", required=True)
    decision = commands.add_parser("decision-report", help="Retrieve a final review decision")
    decision.add_argument("--decision-id", type=UUID, required=True)
    for name, help_text in (
        ("review-queue", "List pending submissions"),
        ("snapshot-history", "List accepted snapshots"),
    ):
        page = commands.add_parser(name, help=help_text)
        page.add_argument("--dataset-id", type=UUID, required=True)
        page.add_argument("--limit", type=int, default=50)
        page.add_argument("--offset", type=int, default=0)
    current = commands.add_parser("snapshot-head", help="Read the current accepted snapshot")
    current.add_argument("--dataset-id", type=UUID, required=True)
    snapshot = commands.add_parser(
        "snapshot-report", help="Retrieve a historical accepted snapshot"
    )
    snapshot.add_argument("--snapshot-id", type=UUID, required=True)
    snapshot.add_argument(
        "--include-values", action="store_true", help="Include private canonical rows"
    )
    snapshot.add_argument("--limit", type=int, default=100)
    snapshot.add_argument("--after-key")
    account = commands.add_parser("create-user", help="Provision a local account")
    account.add_argument("--username", required=True)
    account.add_argument("--display-name", required=True)
    account.add_argument("--password-stdin", action="store_true")
    reset = commands.add_parser("reset-password", help="Reset password and revoke sessions")
    reset.add_argument("--user-id", type=UUID, required=True)
    reset.add_argument("--password-stdin", action="store_true")
    for command in ("disable-user", "enable-user"):
        state = commands.add_parser(command, help="Change the account activation state")
        state.add_argument("--user-id", type=UUID, required=True)
    bootstrap = commands.add_parser(
        "bootstrap-workspace", help="Create a workspace and grant an admin"
    )
    bootstrap.add_argument("--workspace-slug", required=True)
    bootstrap.add_argument("--workspace-name", required=True)
    bootstrap.add_argument("--admin-user-id", type=UUID, required=True)
    for command, description in (
        ("invite-customer", "Create a new customer workspace and initial admin invitation"),
        ("reissue-customer-invite", "Replace enrollment for an empty customer workspace"),
    ):
        invite = commands.add_parser(command, help=description)
        if command == "invite-customer":
            invite.add_argument("--workspace-slug", required=True)
            invite.add_argument("--workspace-name", required=True)
        else:
            invite.add_argument("--workspace-id", type=UUID, required=True)
        invite.add_argument("--username", required=True)
        invite.add_argument("--display-name", required=True)
        invite.add_argument("--expires-hours", type=int, default=48)
    cancel_invite = commands.add_parser(
        "revoke-customer-invite", help="Revoke a pending initial enrollment"
    )
    cancel_invite.add_argument("--workspace-id", type=UUID, required=True)
    cancel_invite.add_argument("--invitation-id", type=UUID, required=True)
    member = commands.add_parser("set-member", help="Grant or remove a workspace role")
    member.add_argument("--workspace-id", type=UUID, required=True)
    member.add_argument("--user-id", type=UUID, required=True)
    member.add_argument(
        "--role", choices=["admin", "contributor", "reviewer", "viewer", "remove"], required=True
    )
    return parser


def _read_password(use_stdin: bool) -> str:
    if use_stdin:
        # Explicit automation mode: no password in process argv or output.
        value = sys.stdin.readline(1024).rstrip("\r\n")
        if not value:
            raise IngestionError("invalid_password", "No password supplied")
        return value
    if not sys.stdin.isatty():
        raise IngestionError("invalid_password", "Use an interactive terminal or --password-stdin")
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Confirm password: "):
        raise IngestionError("invalid_password", "Passwords do not match")
    return password


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = Settings()
        engine = build_engine(settings)
        try:
            if not database_ready(engine):
                raise IngestionError("database_not_ready", "Start the database and migrate to head")
            with engine.begin() as conn:
                result: dict[str, Any]
                if args.command == "init-dataset":
                    dataset_id = init_dataset(
                        conn,
                        workspace_slug=args.workspace_slug,
                        workspace_name=args.workspace_name,
                        supplier_name=args.supplier_name,
                        dataset_slug=args.dataset_slug,
                        dataset_name=args.dataset_name,
                    )
                    result = {"dataset_id": str(dataset_id)}
                elif args.command == "ingest":
                    try:
                        mapping = MappingSpec.model_validate(
                            loads_strict(read_bounded(args.mapping, MAX_MAPPING_BYTES))
                        )
                    except (ValueError, RecursionError):
                        raise IngestionError(
                            "invalid_mapping", "Mapping must follow the documented schema"
                        ) from None
                    with workspace_write(
                        conn, workspace_for(conn, "dataset", args.dataset_id), settings
                    ) as before:
                        submission_id = ingest(
                            conn,
                            dataset_id=args.dataset_id,
                            path=args.file,
                            mapping=mapping,
                            feed_mode=cast(FeedMode, args.feed_mode),
                            storage_root=settings.storage_dir,
                            quota_before=before,
                        )
                        result = report(conn, submission_id)
                elif args.command == "report":
                    result = report(conn, args.submission_id, include_values=args.include_values)
                elif args.command == "publish-contract":
                    try:
                        contract = parse_contract(read_bounded(args.file, MAX_CONTRACT_BYTES))
                    except (ValueError, RecursionError):
                        raise IngestionError(
                            "invalid_contract", "Contract must follow the documented schema"
                        ) from None
                    with workspace_write(
                        conn, workspace_for(conn, "dataset", args.dataset_id), settings
                    ):
                        result = publish_contract(conn, args.dataset_id, contract)
                elif args.command == "validate":
                    with workspace_write(
                        conn, workspace_for(conn, "submission", args.submission_id), settings
                    ):
                        run_id = validate_submission(conn, args.submission_id, args.contract_id)
                        result = validation_report(conn, run_id)
                elif args.command == "validation-report":
                    result = validation_report(conn, args.run_id)
                elif args.command == "compare":
                    with workspace_write(
                        conn, workspace_for(conn, "validation", args.run_id), settings
                    ):
                        comparison_id = create_comparison(
                            conn,
                            args.run_id,
                            snapshot_id=args.snapshot_id,
                            reference_id=args.reference_id,
                        )
                        result = comparison_report(
                            conn, comparison_id, include_values=args.include_values
                        )
                elif args.command == "comparison-report":
                    result = comparison_report(
                        conn, args.comparison_id, include_values=args.include_values
                    )
                elif args.command == "approve":
                    with workspace_write(
                        conn, workspace_for(conn, "comparison", args.comparison_id), settings
                    ):
                        result = decide(
                            conn,
                            decision="approved",
                            actor=args.actor,
                            note=args.note,
                            comparison_id=args.comparison_id,
                            acknowledge_warnings=args.acknowledge_warnings,
                        )
                elif args.command == "reject":
                    result = decide(
                        conn,
                        decision="rejected",
                        actor=args.actor,
                        note=args.note,
                        comparison_id=args.comparison_id,
                        run_id=args.run_id,
                    )
                elif args.command == "decision-report":
                    result = decision_report(conn, args.decision_id)
                elif args.command == "review-queue":
                    result = review_queue(
                        conn, args.dataset_id, limit=args.limit, offset=args.offset
                    )
                elif args.command == "snapshot-history":
                    result = snapshot_history(
                        conn, args.dataset_id, limit=args.limit, offset=args.offset
                    )
                elif args.command == "snapshot-head":
                    result = current_snapshot(conn, args.dataset_id)
                elif args.command == "snapshot-report":
                    result = snapshot_report(
                        conn,
                        args.snapshot_id,
                        include_values=args.include_values,
                        limit=args.limit,
                        after_key=args.after_key,
                    )
                elif args.command == "create-user":
                    result = create_account(
                        conn, args.username, args.display_name, _read_password(args.password_stdin)
                    )
                elif args.command == "reset-password":
                    reset_password(conn, args.user_id, _read_password(args.password_stdin))
                    result = {"account_id": str(args.user_id), "sessions_revoked": True}
                elif args.command in ("disable-user", "enable-user"):
                    active = args.command == "enable-user"
                    set_active(conn, args.user_id, active)
                    result = {"account_id": str(args.user_id), "active": active}
                elif args.command == "bootstrap-workspace":
                    result = bootstrap_workspace(
                        conn, args.workspace_slug, args.workspace_name, args.admin_user_id
                    )
                elif args.command == "invite-customer":
                    result = provision_customer(
                        conn,
                        args.workspace_slug,
                        args.workspace_name,
                        args.username,
                        args.display_name,
                        args.expires_hours,
                    )
                elif args.command == "reissue-customer-invite":
                    result = reissue_initial(
                        conn,
                        args.workspace_id,
                        args.username,
                        args.display_name,
                        args.expires_hours,
                    )
                elif args.command == "revoke-customer-invite":
                    revoke_invitation(
                        conn, args.workspace_id, args.invitation_id, "local-cli", initial_only=True
                    )
                    result = {"invitation_id": str(args.invitation_id), "revoked": True}
                else:
                    role = None if args.role == "remove" else cast(Role, args.role)
                    result = set_member(conn, args.workspace_id, args.user_id, role)
        finally:
            engine.dispose()
        print(json.dumps(result, indent=2, ensure_ascii=True))
        return 0
    except IngestionError as exc:
        print(
            json.dumps({"error": exc.code, "message": exc.message, "source_row": exc.row}),
            file=sys.stderr,
        )
    except (SQLAlchemyError, ValidationError):
        print(
            json.dumps(
                {"error": "operation_failed", "message": "Check database and configuration"}
            ),
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
