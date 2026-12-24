"""Strict tabular parsing. Never evaluate formulas or trust XLSX dimensions."""

import csv
import io
import stat
import zipfile
from collections.abc import Iterable, Iterator
from datetime import date, datetime, time
from pathlib import Path, PurePosixPath
from xml.etree.ElementTree import ParseError

import openpyxl
from defusedxml.common import DefusedXmlException
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet._read_only import ReadOnlyWorksheet

from dataguard.ingestion.types import (
    MAX_CELL_CHARS,
    MAX_CELLS,
    MAX_COLUMNS,
    MAX_FILE_BYTES,
    MAX_ROWS,
    MAX_TEXT_CHARS,
    MAX_XLSX_ENTRIES,
    MAX_XLSX_EXPANDED,
    Cell,
    IngestionError,
    InputFormat,
    ParsedTable,
    RawRow,
)


def read_bounded(path: Path, limit: int = MAX_FILE_BYTES) -> bytes:
    """Read only regular local files, including at most limit + 1 bytes."""
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise IngestionError("not_regular_file", "Input must be a regular file")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError:
        raise IngestionError("file_unreadable", "Could not read input file") from None
    if not data:
        raise IngestionError("empty_file", "Input is empty")
    if len(data) > limit:
        raise IngestionError("file_too_large", f"Input exceeds {limit} bytes")
    return data


def _header(cells: tuple[Cell, ...]) -> tuple[str, ...]:
    if not cells or len(cells) > MAX_COLUMNS:
        raise IngestionError("header_width", "Header is empty or has too many columns", 1)
    headers: list[str] = []
    for cell in cells:
        value = cell.value
        if (
            cell.formula
            or cell.excel_error
            or not isinstance(value, str)
            or not value.strip()
            or len(value) > MAX_CELL_CHARS
            or len(value.strip()) > 255
            or "\x00" in value
        ):
            raise IngestionError("invalid_header", "Headers must be nonblank text (max 255)", 1)
        headers.append(value.strip())
    if len(headers) != len(set(headers)):
        raise IngestionError("duplicate_header", "Duplicate headers after trimming", 1)
    return tuple(headers)


def _blank(cell: Cell) -> bool:
    return (
        not cell.formula
        and not cell.excel_error
        and (cell.value is None or isinstance(cell.value, str) and not cell.value.strip())
    )


def _trim_excel(cells: tuple[Cell, ...]) -> tuple[Cell, ...]:
    end = len(cells)
    while end and _blank(cells[end - 1]):
        end -= 1
    return cells[:end]


def _collect(records: Iterable[RawRow], format_: InputFormat, sheet: str | None) -> ParsedTable:
    iterator = iter(records)
    first = next(iterator, None)
    if first is None:
        raise IngestionError("empty_table", "Input must contain a header")
    header_cells = _trim_excel(first.cells) if format_ == "xlsx" else first.cells
    headers = _header(header_cells)
    rows: list[RawRow] = []
    blank_rows = 0
    scanned = 0
    text_chars = sum(len(h) for h in headers)
    for row in iterator:
        scanned += 1
        if scanned > MAX_ROWS:
            raise IngestionError("row_limit", f"Input exceeds {MAX_ROWS} records", row.source_row)
        if scanned * len(headers) > MAX_CELLS:
            raise IngestionError("cell_limit", "Input exceeds total cell limit", row.source_row)
        cells = _trim_excel(row.cells) if format_ == "xlsx" else row.cells
        if len(cells) > MAX_COLUMNS:
            raise IngestionError("column_limit", "Input exceeds column limit", row.source_row)
        for cell in cells:
            if isinstance(cell.value, str):
                if len(cell.value) > MAX_CELL_CHARS or "\x00" in cell.value:
                    raise IngestionError(
                        "invalid_cell", "Cell is too large or contains NUL", row.source_row
                    )
                text_chars += len(cell.value)
        if text_chars > MAX_TEXT_CHARS:
            raise IngestionError("text_limit", "Input exceeds expanded text limit", row.source_row)
        if all(_blank(cell) for cell in cells):
            blank_rows += 1
            continue
        if format_ == "xlsx" and len(cells) < len(headers):
            cells += (Cell(None),) * (len(headers) - len(cells))
        if len(cells) != len(headers):
            raise IngestionError("row_width", "Record width differs from header", row.source_row)
        rows.append(RawRow(row.source_row, cells))
    return ParsedTable(format_, sheet, headers, tuple(rows), blank_rows)


def parse_csv(data: bytes) -> ParsedTable:
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IngestionError("encoding", "CSV must be UTF-8 (optional BOM)") from None
    reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)

    def records() -> Iterator[RawRow]:
        while True:
            start = reader.line_num + 1
            try:
                values = next(reader)
            except StopIteration:
                return
            except csv.Error:
                raise IngestionError("csv_syntax", "Malformed CSV record", start) from None
            if len(values) > MAX_COLUMNS:
                code = "header_width" if start == 1 else "column_limit"
                raise IngestionError(code, "CSV exceeds column limit", start)
            yield RawRow(start, tuple(Cell(value) for value in values))

    return _collect(records(), "csv", None)


def _check_xlsx(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_XLSX_ENTRIES:
                raise IngestionError("archive_limit", "XLSX contains too many entries")
            if sum(info.file_size for info in infos) > MAX_XLSX_EXPANDED:
                raise IngestionError("archive_limit", "XLSX expanded size exceeds limit")
            names = set()
            for info in infos:
                name = info.filename
                path = PurePosixPath(name)
                if (
                    name in names
                    or path.is_absolute()
                    or ".." in path.parts
                    or "\\" in name
                    or info.flag_bits & 1
                ):
                    raise IngestionError("unsafe_archive", "Invalid or encrypted XLSX archive")
                names.add(name)
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise IngestionError("unsafe_archive", "Unsupported XLSX compression")
                if "vbaproject" in name.lower() or name.lower().startswith("xl/externallinks/"):
                    raise IngestionError(
                        "unsafe_archive", "Macros and external links are unsupported"
                    )
            if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                raise IngestionError("invalid_xlsx", "Input is not a supported XLSX workbook")
    except zipfile.BadZipFile:
        raise IngestionError("invalid_xlsx", "Invalid XLSX archive") from None


def xlsx_sheet_names(data: bytes) -> list[str]:
    """Inspect only data worksheet names, with the same archive and XML policy."""
    _check_xlsx(data)
    if not openpyxl.DEFUSEDXML:
        raise IngestionError("xml_protection", "Protected XLSX XML parser is unavailable")
    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=False, keep_links=False
        )
        try:
            return [
                name
                for name in workbook.sheetnames
                if isinstance(workbook[name], ReadOnlyWorksheet)
            ]
        finally:
            workbook.close()
    except (
        zipfile.BadZipFile,
        InvalidFileException,
        DefusedXmlException,
        ParseError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        OSError,
        OverflowError,
    ):
        raise IngestionError("invalid_xlsx", "Could not parse XLSX workbook") from None


def parse_xlsx(data: bytes, sheet: str | None) -> ParsedTable:
    _check_xlsx(data)
    if not openpyxl.DEFUSEDXML:
        raise IngestionError("xml_protection", "Protected XLSX XML parser is unavailable")
    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=False, keep_links=False
        )
        try:
            if sheet is None:
                if len(workbook.sheetnames) != 1:
                    raise IngestionError(
                        "sheet_required", "Select a worksheet for multi-sheet XLSX"
                    )
                sheet = workbook.sheetnames[0]
            if sheet not in workbook.sheetnames:
                raise IngestionError("unknown_sheet", "Requested worksheet does not exist")
            candidate = workbook[sheet]
            if not isinstance(candidate, ReadOnlyWorksheet):
                raise IngestionError("invalid_sheet", "Requested sheet is not a data worksheet")
            candidate.reset_dimensions()

            def records() -> Iterator[RawRow]:
                for number, cells in enumerate(candidate.iter_rows(), 1):
                    if len(cells) > MAX_COLUMNS:
                        raise IngestionError(
                            "column_limit", "Worksheet exceeds column limit", number
                        )
                    result = []
                    for cell in cells:
                        value = cell.value
                        if value is not None and not isinstance(
                            value, (str, int, float, bool, date, datetime, time)
                        ):
                            raise IngestionError(
                                "unsupported_cell", "Unsupported XLSX cell", number
                            )
                        result.append(Cell(value, cell.data_type == "f", cell.data_type == "e"))
                    yield RawRow(number, tuple(result))

            return _collect(records(), "xlsx", sheet)
        finally:
            workbook.close()
    except IngestionError:
        raise
    except (
        zipfile.BadZipFile,
        InvalidFileException,
        DefusedXmlException,
        ParseError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        OSError,
        OverflowError,
    ):
        raise IngestionError("invalid_xlsx", "Could not parse XLSX workbook") from None


def parse_file(data: bytes, suffix: str, sheet: str | None = None) -> ParsedTable:
    if not data:
        raise IngestionError("empty_file", "Input is empty")
    if len(data) > MAX_FILE_BYTES:
        raise IngestionError("file_too_large", f"Input exceeds {MAX_FILE_BYTES} bytes")
    if suffix.lower() == ".csv":
        if sheet is not None:
            raise IngestionError("unexpected_sheet", "CSV does not support worksheet selection")
        return parse_csv(data)
    if suffix.lower() == ".xlsx":
        return parse_xlsx(data, sheet)
    raise IngestionError("unsupported_format", "Only .csv and .xlsx are supported")
