"""Deterministic normalization. Never guess or silently coerce identifiers."""

import hashlib
import math
import re
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from dataguard.ingestion.parsers import parse_file, read_bounded
from dataguard.ingestion.types import (
    MAX_FILE_BYTES,
    Cell,
    ColumnMapping,
    Finding,
    IngestionError,
    MappingSpec,
    NormalizedRow,
    ParsedTable,
    PreparedFile,
    Scalar,
)


class ConversionError(ValueError):
    """Conversion failure with a stable, non-sensitive field-level code."""


def convert(cell: Cell, column: ColumnMapping) -> Scalar:
    value = cell.value
    kind = column.kind
    if cell.formula:
        raise ConversionError("formula_not_supported")
    if cell.excel_error:
        raise ConversionError("excel_error")
    if value is None or isinstance(value, str) and not value.strip():
        if column.nullable:
            return None
        raise ConversionError("missing_value")
    if kind == "string":
        # Excel numeric display formatting cannot reliably recover leading zeroes.
        if not isinstance(value, str):
            raise ConversionError("expected_text")
        return value
    if kind == "date":
        if isinstance(value, datetime):
            if value.time() != time(0):
                raise ConversionError("invalid_date")
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
            try:
                return date.fromisoformat(value.strip()).isoformat()
            except ValueError:
                pass
        raise ConversionError("invalid_date")
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if type(value) is int and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            token = value.strip().lower()
            if token in ("true", "1"):
                return True
            if token in ("false", "0"):
                return False
        raise ConversionError("invalid_boolean")
    if kind == "integer":
        if type(value) is int:
            number = value
        elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
            if abs(value) >= 2**53:
                raise ConversionError("integer_precision")
            number = int(value)
        elif isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]{1,19}", value.strip()):
            number = int(value.strip())
        else:
            raise ConversionError("invalid_integer")
        if not -(2**63) <= number <= 2**63 - 1:
            raise ConversionError("integer_range")
        return number
    # JSON decimal string, never a binary float. Decimal scale is retained.
    if isinstance(value, bool):
        raise ConversionError("invalid_decimal")
    if isinstance(value, str):
        token = value.strip()
        if len(token) > 42 or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", token):
            raise ConversionError("invalid_decimal")
        amount = Decimal(token)
    elif isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ConversionError("invalid_decimal")
        amount = Decimal(str(value))
    else:
        raise ConversionError("invalid_decimal")
    exponent = amount.as_tuple().exponent
    if not isinstance(exponent, int):
        raise ConversionError("invalid_decimal")
    scale = max(0, -exponent)
    integral_digits = max(0, len(amount.as_tuple().digits) + exponent)
    if scale > 12 or integral_digits + scale > 38:
        raise ConversionError("decimal_precision")
    return format(abs(amount) if amount.is_zero() else amount, "f")


def normalize_table(table: ParsedTable, mapping: MappingSpec) -> tuple[NormalizedRow, ...]:
    header_index = {name: index for index, name in enumerate(table.headers)}
    if any(column.source not in header_index for column in mapping.columns):
        raise IngestionError("missing_columns", "One or more mapped headers are absent")
    columns = [(header_index[c.source], c) for c in mapping.columns]
    records = []
    for row in table.rows:
        values: dict[str, Scalar] = {}
        findings = []
        for index, column in columns:
            try:
                values[column.target] = convert(row.cells[index], column)
            except ConversionError as exc:
                values[column.target] = None
                findings.append(Finding(column.target, str(exc)))
        records.append(NormalizedRow(row.source_row, values, tuple(findings)))
    return tuple(records)


def prepare_file(path: Path, mapping: MappingSpec) -> PreparedFile:
    if not path.name or len(path.name) > 255 or "\x00" in path.name:
        raise IngestionError("invalid_filename", "Invalid or overly long filename")
    return prepare_bytes(path.name, read_bounded(path), mapping)


def prepare_bytes(filename: str, data: bytes, mapping: MappingSpec) -> PreparedFile:
    # The HTTP caller supplies bytes, never a client-selected filesystem path.
    if (
        not filename
        or len(filename) > 255
        or "/" in filename
        or "\\" in filename
        or "\x00" in filename
    ):
        raise IngestionError("invalid_filename", "Invalid or overly long filename")
    if not data or len(data) > MAX_FILE_BYTES:
        raise IngestionError("file_size", "File is empty or exceeds the file-size limit")
    table = parse_file(data, Path(filename).suffix, mapping.sheet)
    rows = normalize_table(table, mapping)
    return PreparedFile(filename, data, hashlib.sha256(data).hexdigest(), table, mapping, rows)
