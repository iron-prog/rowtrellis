import hashlib
import io
import zipfile
from dataclasses import replace
from datetime import date, datetime, time

import openpyxl
import pytest
from pydantic import ValidationError

from dataguard.ingestion import parsers
from dataguard.ingestion.normalize import ConversionError, convert, normalize_table, prepare_file
from dataguard.ingestion.parsers import parse_file, read_bounded
from dataguard.ingestion.storage import store_original
from dataguard.ingestion.types import Cell, ColumnMapping, IngestionError, MappingSpec


def spec(*columns, sheet=None):
    return MappingSpec(
        columns=[
            ColumnMapping(source=source, target=target, kind=kind, nullable=nullable)
            for source, target, kind, nullable in columns
        ],
        sheet=sheet,
    )


def workbook_bytes(rows, second_sheet=False):
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Inventory"
    for row in rows:
        worksheet.append(row)
    if second_sheet:
        workbook.create_sheet("Other").append(["other"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def error_code(exc, code):
    assert exc.value.code == code


@pytest.mark.parametrize(
    "config",
    [
        {"columns": []},
        {"columns": [{"source": "SKU", "target": "sku", "kind": "unknown"}]},
        {"columns": [{"source": " SKU ", "target": "sku", "kind": "string"}]},
        {"columns": [{"source": "SKU", "target": "bad name", "kind": "string"}]},
        {"columns": [{"source": "SKU", "target": "sku", "kind": "string", "nullable": "true"}]},
        {"columns": [{"source": "SKU", "target": "sku", "kind": "string", "extra": 1}]},
        {
            "columns": [
                {"source": "SKU", "target": "sku", "kind": "string"},
                {"source": "SKU", "target": "other", "kind": "string"},
            ]
        },
        {
            "columns": [
                {"source": "SKU", "target": "sku", "kind": "string"},
                {"source": "Other", "target": "sku", "kind": "string"},
            ]
        },
    ],
)
def test_bad_mapping(config):
    with pytest.raises(ValidationError):
        MappingSpec.model_validate(config)


def test_csv_bom_multiline_and_blank_rows():
    table = parse_file(
        b'\xef\xbb\xbf SKU ,Notes,Price\r\n0007,"line1\nline2",19.950\r\n,,\r\n0008,keep,0\r\n',
        ".CSV",
    )
    assert table.headers == ("SKU", "Notes", "Price")
    assert table.blank_rows == 1
    assert [row.source_row for row in table.rows] == [2, 5]
    rows = normalize_table(
        table, spec(("SKU", "sku", "string", False), ("Price", "price", "decimal", False))
    )
    assert rows[0].values == {"sku": "0007", "price": "19.950"}
    assert rows[1].values == {"sku": "0008", "price": "0"}
    assert not rows[0].findings


@pytest.mark.parametrize(
    ("data", "suffix", "sheet", "code"),
    [
        (b"", ".csv", None, "empty_file"),
        (b"a\n1\n", ".txt", None, "unsupported_format"),
        (b"a\n1\n", ".csv", "sheet", "unexpected_sheet"),
        (b"\xff", ".csv", None, "encoding"),
        (b"\n", ".csv", None, "header_width"),
        (b"a,\n1,2\n", ".csv", None, "invalid_header"),
        (b"a, a\n1,2\n", ".csv", None, "duplicate_header"),
        (b"a,b\n1\n", ".csv", None, "row_width"),
        (b'a,b\n"unterminated', ".csv", None, "csv_syntax"),
        (b"a\nabc\x00def\n", ".csv", None, "invalid_cell"),
        (b"not a zip", ".xlsx", None, "invalid_xlsx"),
    ],
)
def test_structure_errors(data, suffix, sheet, code):
    with pytest.raises(IngestionError) as exc:
        parse_file(data, suffix, sheet)
    error_code(exc, code)


@pytest.mark.parametrize(
    ("constant", "limit", "data", "code"),
    [
        ("MAX_FILE_BYTES", 4, b"a\nxyz", "file_too_large"),
        ("MAX_ROWS", 1, b"a\n1\n2\n", "row_limit"),
        ("MAX_CELLS", 3, b"a,b\n1,2\n3,4\n", "cell_limit"),
        ("MAX_COLUMNS", 1, b"a,b\n1,2\n", "header_width"),
        ("MAX_COLUMNS", 1, b"a\n1,2\n", "column_limit"),
        ("MAX_CELL_CHARS", 2, b"a\nxxy\n", "invalid_cell"),
        ("MAX_TEXT_CHARS", 3, b"a\nxyz\n", "text_limit"),
    ],
)
def test_parse_limits(monkeypatch, constant, limit, data, code):
    monkeypatch.setattr(parsers, constant, limit)
    with pytest.raises(IngestionError) as exc:
        parse_file(data, ".csv")
    error_code(exc, code)


def test_read_bounded(tmp_path):
    path = tmp_path / "a.csv"
    path.write_bytes(b"1234")
    assert read_bounded(path, 4) == b"1234"
    for candidate, limit, code in [
        (path, 3, "file_too_large"),
        (tmp_path, 4, "not_regular_file"),
        (tmp_path / "missing", 4, "file_unreadable"),
    ]:
        with pytest.raises(IngestionError) as exc:
            read_bounded(candidate, limit)
        error_code(exc, code)
    path.write_bytes(b"")
    with pytest.raises(IngestionError) as exc:
        read_bounded(path)
    error_code(exc, "empty_file")


def test_header_only_is_valid_staging():
    table = parse_file(b"SKU\n", ".csv")
    assert table.rows == ()
    assert normalize_table(table, spec(("SKU", "sku", "string", False))) == ()


def test_missing_mapping_column():
    with pytest.raises(IngestionError) as exc:
        normalize_table(parse_file(b"a\n1", ".csv"), spec(("missing", "sku", "string", False)))
    error_code(exc, "missing_columns")


def test_xlsx_preserves_text_and_typed_date_and_detects_formulas():
    data = workbook_bytes(
        [
            ["SKU", "Price", "Date", "Stock"],
            ["0007", 12.5, datetime(2026, 12, 24), 3],
            [7, "=SUM(1,2)", date(2026, 12, 24), None],
            [None, None, None, None],
            ["0009", 4, date(2026, 12, 25), 5],
        ]
    )
    table = parse_file(data, ".xlsx")
    rows = normalize_table(
        table,
        spec(
            ("SKU", "sku", "string", False),
            ("Price", "price", "decimal", False),
            ("Date", "date", "date", False),
            ("Stock", "stock", "integer", True),
        ),
    )
    assert table.sheet == "Inventory"
    assert table.blank_rows == 1
    assert [r.source_row for r in rows] == [2, 3, 5]
    assert rows[0].values == {"sku": "0007", "price": "12.5", "date": "2026-12-24", "stock": 3}
    assert [f.code for f in rows[1].findings] == ["expected_text", "formula_not_supported"]
    assert rows[1].values["stock"] is None


def test_xlsx_sheet_selection():
    data = workbook_bytes([["SKU"], ["0001"]], second_sheet=True)
    with pytest.raises(IngestionError) as exc:
        parse_file(data, ".xlsx")
    error_code(exc, "sheet_required")
    with pytest.raises(IngestionError) as exc:
        parse_file(data, ".xlsx", "Missing")
    error_code(exc, "unknown_sheet")
    assert parse_file(data, ".xlsx", "Inventory").headers == ("SKU",)


def test_xlsx_nontext_header():
    with pytest.raises(IngestionError) as exc:
        parse_file(workbook_bytes([[123], ["value"]]), ".xlsx")
    error_code(exc, "invalid_header")


def test_xlsx_data_beyond_header_is_error():
    with pytest.raises(IngestionError) as exc:
        parse_file(workbook_bytes([["SKU"], ["a", "unexpected"]]), ".xlsx")
    error_code(exc, "row_width")


def test_excel_error_cell():
    table = parse_file(workbook_bytes([["SKU"], ["#DIV/0!"]]), ".xlsx")
    rows = normalize_table(table, spec(("SKU", "sku", "string", False)))
    assert rows[0].findings[0].code == "excel_error"


@pytest.mark.parametrize(
    "name",
    ["../outside", "/absolute", "xl/vbaProject.bin", "xl/externalLinks/link.xml", "back\\slash"],
)
def test_unsafe_xlsx(name):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, b"content")
    with pytest.raises(IngestionError) as exc:
        parse_file(buffer.getvalue(), ".xlsx")
    error_code(exc, "unsafe_archive")


@pytest.mark.parametrize("constant", ["MAX_XLSX_ENTRIES", "MAX_XLSX_EXPANDED"])
def test_xlsx_archive_limits(monkeypatch, constant):
    data = workbook_bytes([["SKU"], ["001"]])
    monkeypatch.setattr(parsers, constant, 1)
    with pytest.raises(IngestionError) as exc:
        parse_file(data, ".xlsx")
    error_code(exc, "archive_limit")


def test_xlsx_empty_archive_and_protection(monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("not_workbook", b"x")
    with pytest.raises(IngestionError) as exc:
        parse_file(buffer.getvalue(), ".xlsx")
    error_code(exc, "invalid_xlsx")
    data = workbook_bytes([["SKU"]])
    monkeypatch.setattr(openpyxl, "DEFUSEDXML", False)
    with pytest.raises(IngestionError) as exc:
        parse_file(data, ".xlsx")
    error_code(exc, "xml_protection")


def test_xlsx_corrupt_xml():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "not xml")
        archive.writestr("xl/workbook.xml", "not xml")
    with pytest.raises(IngestionError) as exc:
        parse_file(buffer.getvalue(), ".xlsx")
    error_code(exc, "invalid_xlsx")


@pytest.mark.parametrize(
    ("kind", "value", "nullable", "expected"),
    [
        ("string", " 0007 ", False, " 0007 "),
        ("string", "", True, None),
        ("integer", " -12 ", False, -12),
        ("integer", 7, False, 7),
        ("integer", 2.0, False, 2),
        ("decimal", "0.0000", False, "0.0000"),
        ("decimal", "-.50", False, "-0.50"),
        ("decimal", 0.01, False, "0.01"),
        ("decimal", 3, False, "3"),
        ("date", "2024-02-29", False, "2024-02-29"),
        ("date", date(2026, 1, 1), False, "2026-01-01"),
        ("date", datetime(2026, 1, 1), False, "2026-01-01"),
        ("boolean", True, False, True),
        ("boolean", 0, False, False),
        ("boolean", " TRUE ", False, True),
        ("boolean", "0", False, False),
    ],
)
def test_convert_valid(kind, value, nullable, expected):
    assert (
        convert(Cell(value), ColumnMapping(source="A", target="a", kind=kind, nullable=nullable))
        == expected
    )


@pytest.mark.parametrize(
    ("kind", "value", "code"),
    [
        ("string", None, "missing_value"),
        ("string", 7, "expected_text"),
        ("integer", True, "invalid_integer"),
        ("integer", "1.0", "invalid_integer"),
        ("integer", 2.5, "invalid_integer"),
        ("integer", float("nan"), "invalid_integer"),
        ("integer", 2.0**53, "integer_precision"),
        ("integer", 2**63, "integer_range"),
        ("decimal", True, "invalid_decimal"),
        ("decimal", "1,000.00", "invalid_decimal"),
        ("decimal", "1e2", "invalid_decimal"),
        ("decimal", "1" * 39, "decimal_precision"),
        ("decimal", "0." + "1" * 13, "decimal_precision"),
        ("decimal", float("inf"), "invalid_decimal"),
        ("decimal", date(2026, 1, 1), "invalid_decimal"),
        ("date", "03/04/2026", "invalid_date"),
        ("date", "2025-02-29", "invalid_date"),
        ("date", datetime(2026, 1, 1, 9), "invalid_date"),
        ("date", time(9), "invalid_date"),
        ("boolean", "yes", "invalid_boolean"),
        ("boolean", 2, "invalid_boolean"),
    ],
)
def test_convert_invalid(kind, value, code):
    with pytest.raises(ConversionError, match=code):
        convert(Cell(value), ColumnMapping(source="A", target="a", kind=kind))


def test_original_storage(tmp_path):
    source = tmp_path / "example.csv"
    source.write_bytes(b"SKU\n0001\n")
    prepared = prepare_file(source, spec(("SKU", "sku", "string", False)))
    assert prepared.sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    storage = tmp_path / "files"
    key = store_original(storage, prepared)
    assert key == store_original(storage, prepared)
    destination = storage / key
    assert destination.read_bytes() == source.read_bytes()
    assert list(storage.rglob("*")) == [storage / "sha256", destination.parent, destination]
    with pytest.raises(IngestionError) as exc:
        store_original(storage, replace(prepared, sha256="fake"))
    error_code(exc, "checksum_mismatch")
    destination.write_bytes(b"unexpected")
    with pytest.raises(IngestionError) as exc:
        store_original(storage, prepared)
    error_code(exc, "storage_conflict")
    destination.unlink()
    destination.symlink_to(source)
    with pytest.raises(IngestionError) as exc:
        store_original(storage, prepared)
    error_code(exc, "storage_conflict")


def test_storage_error(tmp_path):
    source = tmp_path / "a.csv"
    source.write_bytes(b"SKU\n001")
    prepared = prepare_file(source, spec(("SKU", "sku", "string", False)))
    with pytest.raises(IngestionError) as exc:
        store_original(source, prepared)
    error_code(exc, "storage_error")


def test_limits_apply_to_blank_rows_and_large_headers(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_CELL_CHARS", 3)
    with pytest.raises(IngestionError) as exc:
        parse_file(b"a\n    \n", ".csv")
    error_code(exc, "invalid_cell")
    with pytest.raises(IngestionError) as exc:
        parse_file(b"   a\n", ".csv")
    error_code(exc, "invalid_header")


def test_xlsx_ignores_false_dimension():
    content = workbook_bytes([["SKU", "Price"], ["0001", 12.5], ["0002", 17]])
    updated = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(updated, "w") as target:
        for item in source.infolist():
            data = source.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                assert b'ref="A1:B3"' in data
                data = data.replace(b'ref="A1:B3"', b'ref="A1:A1"')
            target.writestr(item, data)
    table = parse_file(updated.getvalue(), ".xlsx")
    assert table.headers == ("SKU", "Price")
    assert [r.source_row for r in table.rows] == [2, 3]
