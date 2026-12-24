"""Pure business-rule evaluation over canonical, normalized source rows."""

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from dataguard.ingestion.types import Kind, NormalizedRow
from dataguard.validation.contract import (
    AllowedRule,
    CompareRule,
    Contract,
    LengthRule,
    RangeRule,
    Rule,
    Severity,
    TypedValue,
    UniqueRule,
    ordered_le,
    typed_value,
)

MAX_STORED_ISSUES = 10_000
SEVERITIES: tuple[Severity, ...] = ("error", "warning", "info")
# Only codes emitted by the ingestion normalizer are exposed in a business report.
NORMALIZATION_CODES = frozenset(
    {
        "formula_not_supported",
        "excel_error",
        "missing_value",
        "expected_text",
        "invalid_date",
        "invalid_boolean",
        "integer_precision",
        "invalid_integer",
        "integer_range",
        "invalid_decimal",
        "decimal_precision",
    }
)


@dataclass(frozen=True, slots=True)
class Finding:
    severity: Severity
    code: str
    message: str
    source_row: int | None = None
    field: str | None = None
    rule_id: str | None = None
    conversion_code: str | None = None


@dataclass(frozen=True, slots=True)
class ValidationResult:
    row_count: int
    counts: dict[Severity, int]
    findings: tuple[Finding, ...]

    @property
    def outcome(self) -> str:
        if self.counts["error"]:
            return "block"
        if self.counts["warning"]:
            return "review"
        return "pass"


@dataclass
class Collector:
    counts: dict[Severity, int] = field(default_factory=lambda: dict.fromkeys(SEVERITIES, 0))
    samples: dict[Severity, list[Finding]] = field(
        default_factory=lambda: {severity: [] for severity in SEVERITIES}
    )

    def add(self, item: Finding) -> None:
        self.counts[item.severity] += 1
        bucket = self.samples[item.severity]
        if len(bucket) < MAX_STORED_ISSUES:
            bucket.append(item)

    def finish(self, row_count: int) -> ValidationResult:
        # Severity priority keeps blocking errors visible even when warnings are numerous.
        findings: list[Finding] = []
        for severity in SEVERITIES:
            findings.extend(self.samples[severity][: MAX_STORED_ISSUES - len(findings)])
        return ValidationResult(row_count, self.counts.copy(), tuple(findings))


@dataclass(frozen=True, slots=True)
class TypedRow:
    source_row: int
    values: dict[str, TypedValue]


Key = tuple[TypedValue, ...]


def key_for(values: Mapping[str, TypedValue], fields: Sequence[str]) -> Key | None:
    if all(name in values for name in fields):
        return tuple(values[name] for name in fields)
    return None


def duplicate_counts(rows: Sequence[TypedRow], fields: Sequence[str]) -> Counter[Key]:
    return Counter(key for row in rows if (key := key_for(row.values, fields)) is not None)


def schema_findings(
    contract: Contract, mapped_fields: Mapping[str, Kind]
) -> tuple[set[str], Iterator[Finding]]:
    kinds = {field.name: field.kind for field in contract.fields}
    usable = {name for name, kind in kinds.items() if mapped_fields.get(name) == kind}

    def findings() -> Iterator[Finding]:
        for name in sorted(kinds.keys() - mapped_fields.keys()):
            yield Finding("error", "unmapped_field", "Contract field is not mapped", field=name)
        for name in sorted(kinds.keys() & mapped_fields.keys() - usable):
            yield Finding(
                "error", "field_kind_mismatch", "Mapped type differs from contract", field=name
            )
        if not contract.allow_extra_fields:
            for name in sorted(mapped_fields.keys() - kinds.keys()):
                yield Finding(
                    "error", "unexpected_field", "Mapped field is not declared", field=name
                )

    return usable, findings()


def typed_rows(
    contract: Contract, rows: Sequence[NormalizedRow], usable: set[str], collector: Collector
) -> list[TypedRow]:
    result = []
    for row in rows:
        invalid = {finding.field for finding in row.findings}
        for finding in row.findings:
            collector.add(
                Finding(
                    "error",
                    "normalization_error",
                    "Source value could not be normalized",
                    row.source_row,
                    finding.field,
                    conversion_code=finding.code
                    if finding.code in NORMALIZATION_CODES
                    else "unknown",
                )
            )
        values: dict[str, TypedValue] = {}
        for spec in contract.fields:
            name = spec.name
            if name not in usable or name in invalid:
                continue
            if name not in row.values:
                collector.add(
                    Finding(
                        "error",
                        "missing_staged_field",
                        "Mapped value is absent",
                        row.source_row,
                        name,
                    )
                )
                continue
            value = row.values[name]
            if value is None:
                if spec.required:
                    collector.add(
                        Finding(
                            "error",
                            "required_value",
                            "Required value is missing",
                            row.source_row,
                            name,
                        )
                    )
                continue
            try:
                values[name] = typed_value(spec.kind, value)
            except ValueError:
                collector.add(
                    Finding(
                        "error",
                        "invalid_type",
                        "Value has an invalid canonical type",
                        row.source_row,
                        name,
                    )
                )
        result.append(TypedRow(row.source_row, values))
    return result


def compare(op: str, left: TypedValue, right: TypedValue) -> bool:
    if op == "eq":
        return left == right
    if op == "ne":
        return left != right
    if op == "le":
        return ordered_le(left, right)
    if op == "ge":
        return ordered_le(right, left)
    if op == "lt":
        return not ordered_le(right, left)
    return not ordered_le(left, right)  # validated "gt"


@dataclass(frozen=True, slots=True)
class CompiledRule:
    rule: Rule
    minimum: TypedValue | None = None
    maximum: TypedValue | None = None
    allowed: frozenset[TypedValue] = frozenset()


def compile_rule(rule: Rule, kinds: Mapping[str, Kind]) -> CompiledRule:
    if isinstance(rule, RangeRule):
        kind = kinds[rule.field]
        return CompiledRule(
            rule,
            typed_value(kind, rule.minimum) if rule.minimum is not None else None,
            typed_value(kind, rule.maximum) if rule.maximum is not None else None,
        )
    if isinstance(rule, AllowedRule):
        allowed = frozenset(typed_value(kinds[rule.field], value) for value in rule.values)
        return CompiledRule(rule, allowed=allowed)
    return CompiledRule(rule)


def field_finding(compiled: CompiledRule, row: TypedRow) -> Finding | None:
    rule = compiled.rule
    if isinstance(rule, UniqueRule):
        return None  # evaluated across the entire submission
    if isinstance(rule, CompareRule):
        left, right = row.values.get(rule.left), row.values.get(rule.right)
        if left is not None and right is not None and not compare(rule.op, left, right):
            return Finding(
                rule.severity,
                "comparison_failed",
                "Cross-field comparison failed",
                row.source_row,
                rule.left,
                rule.id,
            )
        return None
    value = row.values.get(rule.field)
    if value is None:
        return None  # required/normalization errors already recorded; optional null is allowed
    if isinstance(rule, RangeRule):
        if (
            compiled.minimum is not None
            and not ordered_le(compiled.minimum, value)
            or compiled.maximum is not None
            and not ordered_le(value, compiled.maximum)
        ):
            return Finding(
                rule.severity,
                "out_of_range",
                "Value is outside the allowed range",
                row.source_row,
                rule.field,
                rule.id,
            )
    elif isinstance(rule, AllowedRule):
        if value not in compiled.allowed:
            return Finding(
                rule.severity,
                "not_allowed",
                "Value is not in the allowed set",
                row.source_row,
                rule.field,
                rule.id,
            )
    elif (
        isinstance(rule, LengthRule)
        and isinstance(value, str)
        and not rule.minimum <= len(value) <= rule.maximum
    ):
        return Finding(
            rule.severity,
            "invalid_length",
            "Text length is outside the allowed range",
            row.source_row,
            rule.field,
            rule.id,
        )
    return None


def validate(
    contract: Contract, mapped_fields: Mapping[str, Kind], rows: Sequence[NormalizedRow]
) -> ValidationResult:
    """Evaluate every row, cap retained diagnostics only; no I/O or mutation."""
    collector = Collector()
    usable, schema_issues = schema_findings(contract, mapped_fields)
    for issue in schema_issues:
        collector.add(issue)
    if not rows and not contract.allow_empty:
        collector.add(Finding("error", "empty_submission", "Submission contains no data rows"))

    typed = typed_rows(contract, sorted(rows, key=lambda row: row.source_row), usable, collector)
    key_counts = duplicate_counts(typed, contract.primary_key)
    kinds = {spec.name: spec.kind for spec in contract.fields}
    compiled = [compile_rule(rule, kinds) for rule in contract.rules]
    unique_counts = {
        rule.id: duplicate_counts(typed, rule.fields)
        for rule in contract.rules
        if isinstance(rule, UniqueRule)
    }
    for row in typed:
        key = key_for(row.values, contract.primary_key)
        if key is not None and key_counts[key] > 1:
            collector.add(
                Finding(
                    "error", "duplicate_primary_key", "Primary key is not unique", row.source_row
                )
            )
        for item in compiled:
            rule = item.rule
            if isinstance(rule, UniqueRule):
                key = key_for(row.values, rule.fields)
                if key is not None and unique_counts[rule.id][key] > 1:
                    collector.add(
                        Finding(
                            rule.severity,
                            "duplicate_value",
                            "Unique rule failed",
                            row.source_row,
                            rule_id=rule.id,
                        )
                    )
            elif (finding := field_finding(item, row)) is not None:
                collector.add(finding)
    return collector.finish(len(rows))
