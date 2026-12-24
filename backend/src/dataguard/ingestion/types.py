"""Explicit mapping configuration and loss-aware normalized record types."""

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ROWS = 25_000
MAX_COLUMNS = 256
MAX_CELLS = 500_000
MAX_CELL_CHARS = 32_768
MAX_TEXT_CHARS = 20_000_000
MAX_MAPPING_BYTES = 256 * 1024
MAX_XLSX_EXPANDED = 80 * 1024 * 1024
MAX_XLSX_ENTRIES = 512

Scalar = str | int | bool | None
CellValue = str | int | float | bool | date | datetime | time | None
Kind = Literal["string", "integer", "decimal", "date", "boolean"]
FeedMode = Literal["full", "delta"]
InputFormat = Literal["csv", "xlsx"]


class IngestionError(Exception):
    """Safe diagnostic without source cell content."""

    def __init__(self, code: str, message: str, row: int | None = None):
        super().__init__(message)
        self.code, self.message, self.row = code, message, row


class ColumnMapping(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    source: str = Field(min_length=1, max_length=255)
    target: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")
    kind: Kind
    nullable: bool = False

    @field_validator("source")
    @classmethod
    def exact_header(cls, value: str) -> str:
        if value != value.strip() or not value.strip():
            raise ValueError("source must be a nonblank, trimmed header")
        return value


class MappingSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    columns: list[ColumnMapping] = Field(min_length=1, max_length=MAX_COLUMNS)
    sheet: str | None = Field(default=None, min_length=1, max_length=31)

    @model_validator(mode="after")
    def unique_columns(self) -> "MappingSpec":
        for attr in ("source", "target"):
            values = [getattr(column, attr) for column in self.columns]
            if len(values) != len(set(values)):
                raise ValueError(f"duplicate mapping {attr}")
        return self


@dataclass(frozen=True, slots=True)
class Cell:
    value: CellValue
    formula: bool = False
    excel_error: bool = False


@dataclass(frozen=True, slots=True)
class RawRow:
    source_row: int
    cells: tuple[Cell, ...]


@dataclass(frozen=True, slots=True)
class ParsedTable:
    format: InputFormat
    sheet: str | None
    headers: tuple[str, ...]
    rows: tuple[RawRow, ...]
    blank_rows: int


@dataclass(frozen=True, slots=True)
class Finding:
    field: str
    code: str


@dataclass(frozen=True, slots=True)
class NormalizedRow:
    source_row: int
    values: dict[str, Scalar]
    findings: tuple[Finding, ...]


@dataclass(frozen=True, slots=True)
class PreparedFile:
    original_name: str
    data: bytes
    sha256: str
    table: ParsedTable
    mapping: MappingSpec
    rows: tuple[NormalizedRow, ...]
