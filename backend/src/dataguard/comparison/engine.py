"""Pure, bounded, typed full/delta comparison. No I/O or approval side effects."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from dataguard.ingestion.types import (
    MAX_CELLS,
    MAX_ROWS,
    MAX_TEXT_CHARS,
    FeedMode,
    IngestionError,
    Kind,
    NormalizedRow,
    Scalar,
)
from dataguard.validation.contract import Contract, typed_value
from dataguard.validation.engine import ValidationResult, validate

ENGINE_VERSION = "1.0.0"
MAX_CHANGE_DETAILS = 10_000
ChangeKind = Literal["added", "removed", "modified"]


def json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


def schema_compatible(old: Contract, new: Contract) -> bool:
    """Rules and requiredness may evolve; key and typed field shape must not."""
    return old.primary_key == new.primary_key and {f.name: f.kind for f in old.fields} == {
        f.name: f.kind for f in new.fields
    }


def canonical_value(kind: Kind, value: object) -> Scalar:
    if value is None:
        return None
    typed = typed_value(kind, value)
    if isinstance(typed, Decimal):
        # Decimal.normalize() can round using the active decimal context.
        # Fixed-point formatting and textual trimming preserve all 38 digits.
        if typed.is_zero():
            return "0"
        raw = format(typed, "f")
        return raw.rstrip("0").rstrip(".") if "." in raw else raw
    if isinstance(typed, date):
        return typed.isoformat()
    return typed


@dataclass(frozen=True, slots=True)
class Record:
    key: str
    source_row: int
    data: dict[str, Scalar]


def record_key(contract: Contract, values: Mapping[str, Scalar]) -> str:
    kinds = {field.name: field.kind for field in contract.fields}
    components = []
    for name in contract.primary_key:
        value = canonical_value(kinds[name], values.get(name))
        if value is None:
            raise IngestionError("invalid_key", "Historical key must be complete")
        components.append([name, kinds[name], value])
    return hashlib.sha256(json_bytes(components)).hexdigest()


def check_limits(records: Mapping[str, Record], field_count: int) -> None:
    if len(records) > MAX_ROWS or len(records) * field_count > MAX_CELLS:
        raise IngestionError("comparison_limit", "Proposed dataset exceeds row or cell limits")
    chars = sum(
        len(value)
        for record in records.values()
        for value in record.data.values()
        if isinstance(value, str)
    )
    if chars > MAX_TEXT_CHARS:
        raise IngestionError("comparison_limit", "Proposed dataset exceeds text limit")


def index_rows(
    contract: Contract,
    rows: Iterable[NormalizedRow],
    *,
    allow_extra: bool = False,
) -> dict[str, Record]:
    kinds = {field.name: field.kind for field in contract.fields}
    names = set(kinds)
    result: dict[str, Record] = {}
    for row in rows:
        if row.findings or row.source_row <= 0:
            raise IngestionError(
                "invalid_comparison_data", "Comparison contains invalid source rows"
            )
        keys = set(row.values)
        if not names <= keys or (not allow_extra and keys != names):
            raise IngestionError(
                "invalid_comparison_data", "Comparison rows differ from contract shape"
            )
        try:
            values = {name: canonical_value(kind, row.values[name]) for name, kind in kinds.items()}
            key = record_key(contract, values)
        except ValueError:
            raise IngestionError(
                "invalid_comparison_data", "Comparison contains invalid typed values"
            ) from None
        if key in result:
            raise IngestionError("duplicate_key", "Comparison contains duplicate canonical keys")
        result[key] = Record(key, row.source_row, values)
        if len(result) > MAX_ROWS:
            raise IngestionError("comparison_limit", "Proposed dataset exceeds row or cell limits")
    check_limits(result, len(kinds))
    return result


def state_digest(records: Mapping[str, Record]) -> str:
    """Stable typed business-content digest, independent of source row/order."""
    digest = hashlib.sha256()
    for key in sorted(records):
        digest.update(json_bytes([key, records[key].data]))
        digest.update(b"\n")
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class Change:
    key: str
    kind: ChangeKind
    fields: tuple[str, ...]
    before: Record | None
    after: Record | None


@dataclass(frozen=True, slots=True)
class Comparison:
    baseline_count: int
    incoming_count: int
    projected: dict[str, Record]
    added: int
    modified: int
    removed: int
    unchanged: int
    carried: int
    field_counts: dict[str, int]
    changes: tuple[Change, ...]
    validation: ValidationResult
    projection_keys: tuple[str, ...]


def compare(
    contract: Contract,
    baseline: Mapping[str, Record],
    incoming: Mapping[str, Record],
    mode: FeedMode,
) -> Comparison:
    """Full replaces; delta upserts complete rows and carries omitted keys."""
    if mode not in ("full", "delta"):
        raise IngestionError("invalid_feed", "Feed mode must be full or delta")
    projected = dict(baseline) | dict(incoming) if mode == "delta" else dict(incoming)
    check_limits(projected, len(contract.fields))
    # Verify both sides independently, including removed rows not in the projection.
    check_limits(baseline, len(contract.fields))
    check_limits(incoming, len(contract.fields))

    counts: Counter[str] = Counter()
    fields: Counter[str] = Counter()
    details: dict[ChangeKind, list[Change]] = {"removed": [], "modified": [], "added": []}
    for key in sorted(baseline.keys() | incoming.keys()):
        before, after = baseline.get(key), incoming.get(key)
        kind: ChangeKind
        changed: tuple[str, ...] = ()
        if before is None:
            kind = "added"
        elif after is None:
            if mode == "delta":
                counts["carried"] += 1
                continue
            kind = "removed"
        else:
            changed = tuple(
                sorted(name for name in after.data if before.data[name] != after.data[name])
            )
            if not changed:
                counts["unchanged"] += 1
                continue
            kind = "modified"
            fields.update(changed)
        counts[kind] += 1
        if len(details[kind]) < MAX_CHANGE_DETAILS:
            details[kind].append(Change(key, kind, changed, before, after))
    # Prefer proposed removals, then modifications, then additions when sampling.
    retained: list[Change] = []
    for bucket in details.values():
        retained.extend(bucket[: MAX_CHANGE_DETAILS - len(retained)])
    # Validate the complete prospective dataset, not just the delta rows.
    # Synthetic ordinal is unique even when source rows from different files overlap.
    keys = tuple(sorted(projected))
    result = validate(
        contract,
        {field.name: field.kind for field in contract.fields},
        [NormalizedRow(i, projected[key].data, ()) for i, key in enumerate(keys, 1)],
    )
    return Comparison(
        len(baseline),
        len(incoming),
        projected,
        counts["added"],
        counts["modified"],
        counts["removed"],
        counts["unchanged"],
        counts["carried"],
        dict(sorted(fields.items())),
        tuple(retained),
        result,
        keys,
    )
