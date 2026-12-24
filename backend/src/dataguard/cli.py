"""Local-only administrative CLI. No customer-facing HTTP routes."""

import argparse
import json
import sys
from pathlib import Path
from typing import cast
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from dataguard.config import Settings
from dataguard.db import build_engine, database_ready
from dataguard.ingestion.parsers import read_bounded
from dataguard.ingestion.service import ingest, init_dataset, report
from dataguard.ingestion.types import MAX_MAPPING_BYTES, FeedMode, IngestionError, MappingSpec
from dataguard.validation.contract import MAX_CONTRACT_BYTES, parse_contract
from dataguard.validation.service import publish_contract, validate_submission, validation_report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dataguard", description="Local supplier ingestion and validation"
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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = Settings()
        engine = build_engine(settings)
        try:
            if not database_ready(engine):
                raise IngestionError("database_not_ready", "Start the database and migrate to head")
            with engine.begin() as conn:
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
                        mapping = MappingSpec.model_validate_json(
                            read_bounded(args.mapping, MAX_MAPPING_BYTES)
                        )
                    except ValidationError:
                        raise IngestionError(
                            "invalid_mapping", "Mapping must follow the documented schema"
                        ) from None
                    submission_id = ingest(
                        conn,
                        dataset_id=args.dataset_id,
                        path=args.file,
                        mapping=mapping,
                        feed_mode=cast(FeedMode, args.feed_mode),
                        storage_root=settings.storage_dir,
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
                    result = publish_contract(conn, args.dataset_id, contract)
                elif args.command == "validate":
                    run_id = validate_submission(conn, args.submission_id, args.contract_id)
                    result = validation_report(conn, run_id)
                else:
                    result = validation_report(conn, args.run_id)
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
