"""Pure historical comparison, canonical identity and prospective validation."""

from dataclasses import replace

import pytest

from dataguard.comparison import engine
from dataguard.comparison.engine import (
    canonical_value,
    compare,
    index_rows,
    record_key,
    schema_compatible,
    state_digest,
)
from dataguard.ingestion.types import Finding, IngestionError, MappingSpec, NormalizedRow
from dataguard.validation.contract import Contract
from dataguard.validation.provenance import staging_digest


def contract(**changes):
    return Contract.model_validate(
        {
            "schema_version": 1,
            "fields": [
                {"name": "sku", "kind": "string"},
                {"name": "region", "kind": "string"},
                {"name": "price", "kind": "decimal"},
                {"name": "stock", "kind": "integer"},
                {"name": "active", "kind": "boolean"},
                {"name": "updated", "kind": "date", "required": False},
            ],
            "primary_key": ["sku", "region"],
            "rules": [{"id": "nonnegative", "kind": "range", "field": "stock", "minimum": 0}],
        }
        | changes
    )


def row(number, sku="0001", **changes):
    return NormalizedRow(
        number,
        {
            "sku": sku,
            "region": "IN",
            "price": "12.50",
            "stock": 10,
            "active": True,
            "updated": None,
        }
        | changes,
        (),
    )


def test_exact_canonical_keys_and_digest():
    c = contract(primary_key=["sku", "price", "active"])
    a = index_rows(c, [row(2, price="12345678901234567890123456.123456789012")])
    b = index_rows(c, [row(99, price="12345678901234567890123456.123456789012")])
    d = index_rows(c, [row(2, price="12345678901234567890123456.123456789013")])
    assert a.keys() == b.keys() and state_digest(a) == state_digest(b)
    assert a.keys() != d.keys()
    assert record_key(c, row(3, price="-0.00").values) == record_key(c, row(3, price="0").values)
    assert record_key(c, row(3, price="1.000").values) == record_key(c, row(3, price="1").values)
    assert record_key(c, row(3, sku="0001").values) != record_key(c, row(3, sku="1").values)
    assert record_key(c, row(3, active=False).values) != record_key(c, row(3, active=True).values)
    assert canonical_value("date", "2024-02-29") == "2024-02-29"
    assert canonical_value("integer", 2**63 - 1) == 2**63 - 1
    assert (
        canonical_value("decimal", "-12345678901234567890123456.120000000000")
        == "-12345678901234567890123456.12"
    )


def test_composite_keys_no_delimiter_or_order_collision():
    c = contract()
    a = row(2, sku="A|B", region="C")
    b = row(3, sku="A", region="B|C")
    assert record_key(c, a.values) != record_key(c, b.values)
    reversed_key = contract(primary_key=["region", "sku"])
    assert not schema_compatible(c, reversed_key)
    assert record_key(c, a.values) != record_key(reversed_key, a.values)


def test_full_and_delta_outcomes_and_exact_changes():
    c = contract()
    baseline = index_rows(c, [row(2), row(3, "0002"), row(4, "0003")])
    incoming = index_rows(
        c, [row(100, stock=12, price="12.75"), row(101, "0003", price="12.5000"), row(102, "0004")]
    )
    full = compare(c, baseline, incoming, "full")
    assert (full.added, full.modified, full.removed, full.unchanged, full.carried) == (
        1,
        1,
        1,
        1,
        0,
    )
    assert len(full.projected) == 3
    assert full.field_counts == {"price": 1, "stock": 1}
    modified = full.changes[1]
    assert modified.kind == "modified"
    assert modified.fields == ("price", "stock")
    assert modified.before.source_row == 2 and modified.after.source_row == 100
    assert full.validation.outcome == "pass"
    delta = compare(c, baseline, incoming, "delta")
    assert (delta.added, delta.modified, delta.removed, delta.unchanged, delta.carried) == (
        1,
        1,
        0,
        1,
        1,
    )
    assert len(delta.projected) == 4
    assert state_digest(delta.projected) != state_digest(full.projected)
    assert len(baseline) == 3 and len(incoming) == 3


def test_null_overwrite_full_row_and_decimal_format_not_modified():
    c = contract()
    before = index_rows(c, [row(2, updated="2026-12-24"), row(3, "0002", price="10.00")])
    after = index_rows(c, [row(5, updated=None), row(6, "0002", price="10.0")])
    result = compare(c, before, after, "delta")
    assert result.field_counts == {"updated": 1}
    assert result.modified == 1 and result.unchanged == 1
    assert result.projected[record_key(c, row(2).values)].data["updated"] is None
    assert state_digest(index_rows(c, [row(2, price="10.0")])) == state_digest(
        index_rows(c, [row(7, price="10.00")])
    )


def test_empty_initial_full_delta_and_projection_requiredness():
    c = contract(allow_empty=True)
    baseline = index_rows(c, [row(2)])
    initial = compare(c, {}, baseline, "full")
    assert initial.added == 1 and initial.baseline_count == 0
    full = compare(c, baseline, {}, "full")
    assert full.removed == 1 and full.validation.outcome == "pass"
    delta = compare(c, baseline, {}, "delta")
    assert delta.carried == 1 and delta.projected == baseline
    assert compare(contract(), baseline, {}, "full").validation.outcome == "block"


def test_unique_rule_catches_collision_only_after_delta_merge():
    c = contract(rules=[{"id": "uniq", "kind": "unique", "fields": ["stock"]}])
    baseline = index_rows(c, [row(2, "0001", stock=10)])
    incoming = index_rows(c, [row(2, "0002", stock=10)])
    result = compare(c, baseline, incoming, "delta")
    assert result.validation.outcome == "block"
    assert result.validation.counts["error"] == 2
    assert {f.source_row for f in result.validation.findings} == {1, 2}
    assert len(result.projection_keys) == 2
    assert compare(c, baseline, incoming, "full").validation.outcome == "pass"


def test_contract_compatibility_changes_rules_but_not_shape():
    c = contract()
    new = contract(
        rules=[], fields=[spec.model_dump() | {"required": True} for spec in reversed(c.fields)]
    )
    assert schema_compatible(c, new)
    result = compare(new, index_rows(c, [row(2)]), {}, "delta")
    assert result.validation.outcome == "block"
    assert result.validation.findings[0].field == "updated"
    changed = contract(
        fields=[
            spec.model_dump() | ({"kind": "decimal"} if spec.name == "stock" else {})
            for spec in c.fields
        ],
        rules=[],
    )
    assert not schema_compatible(c, changed)


@pytest.mark.parametrize(
    "rows,code",
    [
        ([row(2, sku=None)], "invalid_key"),
        ([row(2, stock=True)], "invalid_comparison_data"),
        ([row(2, active=1)], "invalid_comparison_data"),
        ([row(2, price="1e3")], "invalid_comparison_data"),
        ([row(0)], "invalid_comparison_data"),
        (
            [replace(row(2), findings=(Finding("price", "invalid_decimal"),))],
            "invalid_comparison_data",
        ),
        ([row(2, unknown="extra")], "invalid_comparison_data"),
        ([replace(row(2), values={"sku": "test"})], "invalid_comparison_data"),
        ([row(2), row(3, price="12.500")], "duplicate_key"),
    ],
)
def test_invalid_index_fails_closed(rows, code):
    with pytest.raises(IngestionError) as exc:
        index_rows(contract(), rows)
    assert exc.value.code == code


def test_extra_fields_project_only_declared_and_invalid_mode():
    c = contract(allow_extra_fields=True)
    incoming = index_rows(c, [row(2, extra="private")], allow_extra=True)
    assert "extra" not in next(iter(incoming.values())).data
    with pytest.raises(IngestionError, match="Feed mode"):
        compare(c, {}, incoming, "unknown")


@pytest.mark.parametrize(
    ("constant", "limit"), [("MAX_ROWS", 1), ("MAX_CELLS", 6), ("MAX_TEXT_CHARS", 1)]
)
def test_bounded_index(monkeypatch, constant, limit):
    monkeypatch.setattr(engine, constant, limit)
    with pytest.raises(IngestionError, match="exceeds"):
        index_rows(contract(), [row(2), row(3, "0002")])


def test_delta_limit_and_priority_cap(monkeypatch):
    c = contract()
    baseline = index_rows(c, [row(2), row(3, "0002"), row(4, "0003")])
    incoming = index_rows(c, [row(2, stock=3), row(6, "0004")])
    monkeypatch.setattr(engine, "MAX_ROWS", 3)
    with pytest.raises(IngestionError, match="exceeds"):
        compare(c, baseline, incoming, "delta")
    monkeypatch.setattr(engine, "MAX_CHANGE_DETAILS", 1)
    full = compare(c, baseline, incoming, "full")
    assert (full.added, full.modified, full.removed) == (1, 1, 2)
    assert len(full.changes) == 1 and full.changes[0].kind == "removed"
    assert full.field_counts == {"stock": 1}


def test_digest_stable_across_order_and_reports_different_input():
    c = contract()
    a = index_rows(c, [row(2), row(3, "0002")])
    b = index_rows(c, [row(19, "0002"), row(77)])
    assert state_digest(a) == state_digest(b)
    mapping = MappingSpec.model_validate(
        {"columns": [{"source": "SKU", "target": "sku", "kind": "string"}]}
    )
    a_rows = [NormalizedRow(2, {"sku": "one"}, ()), NormalizedRow(3, {"sku": "two"}, ())]

    def digest(rows, mode="full", sha="a" * 64):
        return staging_digest(mapping, rows, feed_mode=mode, source_sha256=sha)

    assert digest(a_rows) == digest(list(reversed(a_rows)))
    assert digest(a_rows) != digest([replace(a_rows[0], source_row=4), a_rows[1]])
    assert digest(a_rows) != digest([replace(a_rows[0], values={"sku": "three"}), a_rows[1]])
    assert digest(a_rows) != digest(a_rows, mode="delta")
    assert digest(a_rows) != digest(a_rows, sha="b" * 64)


def test_tightened_warning_rule_applies_to_carried_rows():
    old = contract()
    new = contract(
        rules=[
            {
                "id": "stock-review",
                "kind": "range",
                "field": "stock",
                "maximum": 5,
                "severity": "warning",
            }
        ]
    )
    baseline = index_rows(old, [row(2, stock=10)])
    incoming = index_rows(new, [row(2, "0002", stock=3)])
    result = compare(new, baseline, incoming, "delta")
    assert result.validation.outcome == "review" and result.validation.counts["warning"] == 1
    assert result.carried == 1 and result.added == 1
