"""Pure contract and engine tests: exact types, complete outcomes and bounds."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from dataguard.ingestion.types import Finding, NormalizedRow
from dataguard.validation import engine
from dataguard.validation.contract import (
    Contract,
    contract_digest,
    ordered_le,
    parse_contract,
    typed_value,
)


def contract_document(**changes):
    return {
        "schema_version": 1,
        "fields": [
            {"name": "sku", "kind": "string"},
            {"name": "region", "kind": "string"},
            {"name": "price", "kind": "decimal"},
            {"name": "cost", "kind": "decimal"},
            {"name": "stock", "kind": "integer"},
            {"name": "updated", "kind": "date"},
            {"name": "active", "kind": "boolean", "required": False},
        ],
        "primary_key": ["sku", "region"],
        "rules": [
            {
                "id": "price",
                "kind": "range",
                "field": "price",
                "minimum": "0.00",
                "maximum": "100.00",
            },
            {"id": "region", "kind": "allowed", "field": "region", "values": ["IN", "US"]},
            {"id": "stock", "kind": "range", "field": "stock", "minimum": 0},
            {"id": "date", "kind": "range", "field": "updated", "maximum": "2026-12-31"},
            {"id": "sku", "kind": "length", "field": "sku", "minimum": 2, "maximum": 8},
            {"id": "markup", "kind": "compare", "left": "cost", "op": "le", "right": "price"},
            {
                "id": "stock-warning",
                "kind": "range",
                "field": "stock",
                "maximum": 100,
                "severity": "warning",
            },
            {
                "id": "active",
                "kind": "allowed",
                "field": "active",
                "values": [True],
                "severity": "info",
            },
            {
                "id": "cost-unique",
                "kind": "unique",
                "fields": ["region", "cost"],
                "severity": "warning",
            },
        ],
    } | changes


def row(number, **changes):
    return NormalizedRow(
        number,
        {
            "sku": str(number).zfill(4),
            "region": "IN",
            "price": "12.500",
            "cost": "4.50",
            "stock": 0,
            "updated": "2026-12-31",
            "active": None,
        }
        | changes,
        (),
    )


def evaluate(rows, *, contract=None, mapped=None):
    contract = contract or Contract.model_validate(contract_document())
    if mapped is None:
        mapped = {f.name: f.kind for f in contract.fields}
    return engine.validate(contract, mapped, rows)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"schema_version": True},
        {"schema_version": "1"},
        {"fields": []},
        {"fields": [{"name": "sku", "kind": "string"}, {"name": "sku", "kind": "string"}]},
        {"primary_key": []},
        {"primary_key": ["sku", "sku"]},
        {"primary_key": ["unknown"]},
        {"primary_key": ["active"]},
        {"allow_empty": "true"},
        {"undeclared": True},
        {"rules": [{"kind": "python", "id": "bad", "code": "raise Exception()"}]},
        {"rules": [{"kind": "range", "id": "a", "field": "price", "minimum": 0}]},
        {"rules": [{"kind": "range", "id": "a", "field": "price"}]},
        {"rules": [{"kind": "range", "id": "a", "field": "sku", "minimum": "0"}]},
        {"rules": [{"kind": "range", "id": "a", "field": "price", "minimum": "2", "maximum": "1"}]},
        {"rules": [{"kind": "range", "id": "a", "field": "updated", "minimum": "2026-02-30"}]},
        {"rules": [{"kind": "allowed", "id": "a", "field": "price", "values": ["1.0", "1.00"]}]},
        {"rules": [{"kind": "allowed", "id": "a", "field": "active", "values": [1]}]},
        {"rules": [{"kind": "allowed", "id": "a", "field": "other", "values": ["x"]}]},
        {"rules": [{"kind": "length", "id": "a", "field": "sku", "minimum": 6, "maximum": 2}]},
        {"rules": [{"kind": "length", "id": "a", "field": "stock"}]},
        {"rules": [{"kind": "unique", "id": "a", "fields": ["missing"]}]},
        {"rules": [{"kind": "unique", "id": "a", "fields": ["sku", "sku"]}]},
        {"rules": [{"kind": "unique", "id": str(i), "fields": ["sku"]} for i in range(5)]},
        {"rules": [{"kind": "unique", "id": f"rule{i}", "fields": ["sku"]} for i in range(5)]},
        {"rules": [{"kind": "unique", "id": "same", "fields": ["sku"]}] * 2},
        {"rules": [{"kind": "compare", "id": "a", "left": "price", "op": "lt", "right": "stock"}]},
        {"rules": [{"kind": "compare", "id": "a", "left": "sku", "op": "lt", "right": "region"}]},
        {"rules": [{"kind": "compare", "id": "a", "left": "sku", "op": "eq", "right": "sku"}]},
        {"rules": [{"kind": "compare", "id": "a", "left": "missing", "op": "eq", "right": "sku"}]},
        {
            "rules": [
                {"kind": "range", "id": "a", "field": "stock", "minimum": 1, "severity": "fatal"}
            ]
        },
        {"rules": [{"kind": "length", "id": f"rule{i}", "field": "sku"} for i in range(65)]},
    ],
)
def test_contract_rejects_invalid_documents(changes):
    with pytest.raises(ValidationError):
        Contract.model_validate(contract_document(**changes))


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("integer", True),
        ("integer", "1"),
        ("integer", 2**63),
        ("integer", -(2**63) - 1),
        ("boolean", 1),
        ("boolean", "true"),
        ("decimal", 1),
        ("decimal", 1.0),
        ("decimal", "NaN"),
        ("decimal", "1e3"),
        ("decimal", "0.1234567890123"),
        ("decimal", "1" * 39),
        ("decimal", "01"),
        ("decimal", " 1"),
        ("date", "2026-02-29"),
        ("date", "20261224"),
        ("date", "2026-1-01"),
        ("string", " "),
        ("string", "bad\x00"),
        ("string", "\ud800"),
        ("string", 123),
    ],
)
def test_canonical_type_rejections(kind, value):
    with pytest.raises(ValueError):
        typed_value(kind, value)


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("integer", -(2**63), -(2**63)),
        ("integer", 2**63 - 1, 2**63 - 1),
        ("boolean", False, False),
        ("date", "2024-02-29", date(2024, 2, 29)),
        (
            "decimal",
            "99999999999999999999999999.123456789012",
            Decimal("99999999999999999999999999.123456789012"),
        ),
        ("string", "0001 ", "0001 "),
    ],
)
def test_canonical_type_boundaries(kind, value, expected):
    assert typed_value(kind, value) == expected


def test_digest_is_deterministic_and_sensitive_to_versioned_content():
    contract = Contract.model_validate(contract_document())
    copy = Contract.model_validate_json(contract.model_dump_json())
    assert contract_digest(contract) == contract_digest(copy)
    assert contract_digest(contract) != contract_digest(
        Contract.model_validate(contract_document(allow_empty=True))
    )


def test_outcomes_and_exact_business_findings():
    assert evaluate([row(2)]).outcome == "pass"
    warning = evaluate([row(2, stock=101)])
    assert warning.outcome == "review"
    assert warning.counts == {"error": 0, "warning": 1, "info": 0}
    info = evaluate([row(2, active=False)])
    assert info.outcome == "pass" and info.counts["info"] == 1
    bad = evaluate(
        [row(5, price="-1.00", region="ZZ", stock=-1, updated="2027-01-01", sku="X", active=False)]
    )
    assert bad.outcome == "block"
    assert bad.counts == {"error": 6, "warning": 0, "info": 1}
    assert [f.rule_id for f in bad.findings] == [
        "price",
        "region",
        "stock",
        "date",
        "sku",
        "markup",
        "active",
    ]
    assert all(f.source_row == 5 for f in bad.findings)
    assert "ZZ" not in repr(bad) and "-1.00" not in repr(bad)


def test_primary_and_composite_unique_flags_every_duplicate_and_exact_numeric_equality():
    one = row(2, sku="0001", cost="2.00")
    two = row(5, sku="0001", cost="2.0")
    three = row(9, sku="01", region="US", cost="2.0")
    result = evaluate([three, two, one])
    assert result == evaluate([one, two, three])
    assert result.counts == {"error": 2, "warning": 2, "info": 0}
    assert [(f.code, f.source_row) for f in result.findings] == [
        ("duplicate_primary_key", 2),
        ("duplicate_primary_key", 5),
        ("duplicate_value", 2),
        ("duplicate_value", 5),
    ]


def test_required_optional_and_conversion_failures_are_not_double_counted():
    bad = row(2, sku=None, price=None, cost=None, stock="bad", active=None)
    bad = replace(
        bad, findings=(Finding("price", "invalid_decimal"), Finding("cost", "missing_value"))
    )
    result = evaluate([bad])
    assert [(f.code, f.field) for f in result.findings] == [
        ("normalization_error", "price"),
        ("normalization_error", "cost"),
        ("required_value", "sku"),
        ("invalid_type", "stock"),
    ]
    assert result.findings[0].conversion_code == "invalid_decimal"
    assert result.outcome == "block"


def test_unmapped_wrong_type_and_extra_mapping_even_on_empty_submission():
    contract = Contract.model_validate(contract_document())
    mapping = {f.name: f.kind for f in contract.fields}
    mapping.pop("region")
    mapping["stock"] = "string"
    mapping["ignored"] = "string"
    result = evaluate([], contract=contract, mapped=mapping)
    assert [(f.code, f.field) for f in result.findings] == [
        ("unmapped_field", "region"),
        ("field_kind_mismatch", "stock"),
        ("unexpected_field", "ignored"),
        ("empty_submission", None),
    ]
    accepting = Contract.model_validate(
        contract_document(allow_empty=True, allow_extra_fields=True)
    )
    mapping = {f.name: f.kind for f in accepting.fields} | {"extra": "string"}
    assert evaluate([], contract=accepting, mapped=mapping).outcome == "pass"


def test_missing_staged_field_and_unknown_conversion_code_are_safe():
    record = row(2)
    del record.values["region"]
    record = replace(record, findings=(Finding("sku", "PRIVATE_VALUE"),))
    result = evaluate([record])
    assert [f.code for f in result.findings] == ["normalization_error", "missing_staged_field"]
    assert result.findings[0].conversion_code == "unknown"


@pytest.mark.parametrize(
    ("op", "left", "right", "expected"),
    [
        ("lt", "1.0", "1.00", False),
        ("lt", "1", "2", True),
        ("le", "1.0", "1.00", True),
        ("le", "2", "1", False),
        ("eq", "1.0", "1.00", True),
        ("eq", "1", "2", False),
        ("ne", "1.0", "1.00", False),
        ("ne", "1", "2", True),
        ("ge", "1.0", "1.00", True),
        ("ge", "1", "2", False),
        ("gt", "1.0", "1.00", False),
        ("gt", "2", "1", True),
    ],
)
def test_comparison_operators(op, left, right, expected):
    contract = Contract.model_validate(
        contract_document(
            rules=[{"id": "compare", "kind": "compare", "left": "cost", "right": "price", "op": op}]
        )
    )
    result = evaluate([row(2, cost=left, price=right)], contract=contract)
    assert result.outcome == ("pass" if expected else "block")


def test_optional_unique_nulls_and_numeric_allowed_values():
    contract = Contract.model_validate(
        contract_document(
            rules=[
                {"id": "unique", "kind": "unique", "fields": ["active"]},
                {"id": "allowed", "kind": "allowed", "field": "price", "values": ["12.50"]},
                {
                    "id": "same-region",
                    "kind": "compare",
                    "left": "sku",
                    "right": "region",
                    "op": "ne",
                },
            ]
        )
    )
    assert evaluate([row(2), row(3)], contract=contract).outcome == "pass"
    assert (
        evaluate([row(2, active=False), row(3, active=False)], contract=contract).counts["error"]
        == 2
    )


def test_no_precision_loss_in_decimal_ordering_and_invalid_comparisons():
    assert ordered_le(
        Decimal("99999999999999999999999999.000000000001"),
        Decimal("99999999999999999999999999.000000000002"),
    )
    assert not ordered_le(
        Decimal("99999999999999999999999999.000000000002"),
        Decimal("99999999999999999999999999.000000000001"),
    )
    with pytest.raises(ValueError):
        ordered_le("one", "two")


def test_max_rows_keeps_late_errors_visible_and_counts_all_findings():
    contract = Contract.model_validate(
        {
            "schema_version": 1,
            "fields": [{"name": "id", "kind": "integer"}],
            "primary_key": ["id"],
            "rules": [
                {
                    "id": "warn",
                    "kind": "range",
                    "field": "id",
                    "minimum": 30_000,
                    "severity": "warning",
                },
                {
                    "id": "info",
                    "kind": "range",
                    "field": "id",
                    "minimum": 30_000,
                    "severity": "info",
                },
                {"id": "error", "kind": "range", "field": "id", "maximum": 24_998},
            ],
        }
    )
    rows = [NormalizedRow(i + 2, {"id": i}, ()) for i in range(25_000)]
    result = evaluate(rows, contract=contract)
    assert result.row_count == 25_000 and result.outcome == "block"
    assert result.counts == {"error": 1, "warning": 25_000, "info": 25_000}
    assert len(result.findings) == engine.MAX_STORED_ISSUES
    assert result.findings[0].severity == "error"
    assert result.findings[0].source_row == 25_001
    assert result.findings[-1].severity == "warning"


@pytest.mark.parametrize(
    "data",
    [
        b'{"schema_version":1,"schema_version":1}',
        b'{"schema_version":1,"fields":[{"name":"sku","name":"sku","kind":"string"}],"primary_key":["sku"]}',
        b'{"schema_version":NaN}',
        b"\xff",
        b" " * (256 * 1024 + 1),
    ],
)
def test_contract_loader_rejects_ambiguous_or_invalid_json(data):
    with pytest.raises(ValueError):
        parse_contract(data)


def test_contract_loader_valid_utf8_json():
    contract = Contract.model_validate(contract_document())
    assert parse_contract(contract.model_dump_json().encode()) == contract
