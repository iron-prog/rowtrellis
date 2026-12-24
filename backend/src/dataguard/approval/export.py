"""Exact canonical JSON and spreadsheet-oriented CSV for approved snapshots."""

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection

from dataguard.approval.history import verified_snapshot
from dataguard.ingestion.types import IngestionError
from dataguard.validation.service import audit

MAX_EXPORT_BYTES = 64 * 1024 * 1024
ExportFormat = Literal["json", "csv"]


@dataclass(frozen=True)
class Export:
    content: bytes
    filename: str
    media_type: str
    headers: dict[str, str]


def snapshot_export(
    conn: Connection, snapshot_id: UUID, format: ExportFormat, *, workspace_id: UUID, actor: str
) -> Export:
    row, contract, records = verified_snapshot(conn, snapshot_id, require_values=True)
    if contract is None:
        raise IngestionError("legacy_snapshot", "Legacy snapshot cannot be exported")
    fields = [field.name for field in contract.fields]
    output = bytearray()

    def append(value: str) -> None:
        encoded = value.encode("utf-8")
        if len(output) + len(encoded) > MAX_EXPORT_BYTES:
            raise IngestionError("export_too_large", "Snapshot export exceeds download size limit")
        output.extend(encoded)

    def encode(value: object) -> str:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

    if format == "json":
        metadata = {
            "snapshot_id": str(snapshot_id),
            "dataset_id": str(row["dataset_id"]),
            "version": row["version"],
            "contract_sha256": row["contract_sha256"],
            "state_sha256": row["projected_sha256"],
            "row_count": len(records),
            "fields": [field.model_dump() for field in contract.fields],
        }
        append(encode(metadata)[:-1] + ',"records":[')
        for i, key in enumerate(sorted(records)):
            if i:
                append(",")
            append(encode({"record_key": key, "data": records[key].data}))
        append("]}\n")
        media_type = "application/json"
    else:
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, quoting=csv.QUOTE_ALL)

        def emit(cells: list[object]) -> None:
            writer.writerow(cells)
            append(buffer.getvalue())
            buffer.seek(0)
            buffer.truncate()

        emit(list(fields))
        for key in sorted(records):
            values = records[key].data
            # Every string-typed cell is explicitly text, even if it begins
            # with whitespace, spreadsheet formula syntax, or leading zeros.
            # Exact interchange (including nulls, large numbers) uses JSON.
            emit(
                [
                    "'" + str(values[field.name])
                    if field.kind == "string" and values[field.name] is not None
                    else values[field.name]
                    for field in contract.fields
                ]
            )
        media_type = "text/csv; charset=utf-8"
    content = bytes(output)
    audit(
        conn,
        workspace_id,
        "snapshot_exported",
        "snapshot",
        snapshot_id,
        {"format": format, "row_count": len(records)},
        actor=actor,
    )
    return Export(
        content,
        f"snapshot-v{row['version']}-{snapshot_id}.{format}",
        media_type,
        {
            "X-DataGuard-State-SHA256": row["projected_sha256"],
            "X-DataGuard-Export-SHA256": hashlib.sha256(content).hexdigest(),
            "X-DataGuard-Snapshot-Version": str(row["version"]),
        },
    )
