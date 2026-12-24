"""Version 1 declarative contracts; bounded, strict and non-executable."""

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from dataguard.ingestion.types import MAX_CELL_CHARS, MAX_MAPPING_BYTES, Kind

ENGINE_VERSION = "1.0.0"
MAX_CONTRACT_BYTES = MAX_MAPPING_BYTES
MAX_RULES = 64
MAX_UNIQUE_RULES = 4

Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")]
RuleID = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,79}$")]
KeyFields = Annotated[list[Name], Field(min_length=1, max_length=8)]
Severity = Literal["error", "warning", "info"]
LiteralValue = str | int | bool
TypedValue = str | int | bool | Decimal | date
ORDERED_KINDS = {"integer", "decimal", "date"}


def typed_value(kind: Kind, value: object) -> TypedValue:
    """Accept only the canonical types produced by ingestion (never coerce)."""
    if kind == "integer" and type(value) is int and -(2**63) <= value < 2**63:
        return value
    if kind == "boolean" and type(value) is bool:
        return value
    if isinstance(value, str):
        if (
            kind == "string"
            and value.strip()
            and len(value) <= MAX_CELL_CHARS
            and "\x00" not in value
            and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
        ):
            return value
        if kind == "date" and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return date.fromisoformat(value)
        if (
            kind == "decimal"
            and len(value) <= 40
            and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value)
        ):
            integer_part, _, fraction = value.lstrip("-").partition(".")
            if len(fraction) <= 12 and len(integer_part.lstrip("0")) + len(fraction) <= 38:
                return Decimal(value)
    raise ValueError("Value does not match the canonical field type")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class FieldSpec(StrictModel):
    name: Name
    kind: Kind
    required: bool = True


class RuleBase(StrictModel):
    id: RuleID
    severity: Severity = "error"


class RangeRule(RuleBase):
    kind: Literal["range"]
    field: Name
    minimum: LiteralValue | None = None
    maximum: LiteralValue | None = None


class AllowedRule(RuleBase):
    kind: Literal["allowed"]
    field: Name
    values: list[LiteralValue] = Field(min_length=1, max_length=100)


class LengthRule(RuleBase):
    kind: Literal["length"]
    field: Name
    minimum: int = Field(default=0, ge=0, le=MAX_CELL_CHARS)
    maximum: int = Field(default=MAX_CELL_CHARS, ge=0, le=MAX_CELL_CHARS)


class UniqueRule(RuleBase):
    kind: Literal["unique"]
    fields: KeyFields


class CompareRule(RuleBase):
    kind: Literal["compare"]
    left: Name
    op: Literal["lt", "le", "eq", "ne", "ge", "gt"]
    right: Name


Rule = Annotated[
    RangeRule | AllowedRule | LengthRule | UniqueRule | CompareRule, Field(discriminator="kind")
]


def key_fields_valid(fields: list[str], kinds: dict[str, Kind]) -> bool:
    return len(set(fields)) == len(fields) and all(field in kinds for field in fields)


def ordered_le(left: TypedValue, right: TypedValue) -> bool:
    # Contract validation guarantees compatible types. This helper avoids implicit
    # bool/int equality, mixing dates with strings, and decimal float coercion.
    if isinstance(left, Decimal) and isinstance(right, Decimal):
        return left <= right
    if type(left) is int and type(right) is int:
        return left <= right
    if isinstance(left, date) and isinstance(right, date):
        return left <= right
    raise ValueError("Incompatible ordered values")


class Contract(StrictModel):
    schema_version: Literal[1]
    fields: list[FieldSpec] = Field(min_length=1, max_length=128)
    primary_key: KeyFields
    allow_extra_fields: bool = False
    allow_empty: bool = False
    rules: list[Rule] = Field(default_factory=list, max_length=MAX_RULES)

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("Unsupported contract schema version")
        return value

    @model_validator(mode="after")
    def check_contract(self) -> Self:
        field_specs = {field.name: field for field in self.fields}
        kinds = {field.name: field.kind for field in self.fields}
        if len(field_specs) != len(self.fields):
            raise ValueError("Field names must be unique")
        if not key_fields_valid(self.primary_key, kinds) or any(
            not field_specs[name].required for name in self.primary_key
        ):
            raise ValueError("Primary key must reference distinct required fields")
        if len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("Rule IDs must be unique")
        if sum(isinstance(rule, UniqueRule) for rule in self.rules) > MAX_UNIQUE_RULES:
            raise ValueError("Too many unique rules")
        for rule in self.rules:
            if isinstance(rule, UniqueRule):
                if not key_fields_valid(rule.fields, kinds):
                    raise ValueError("Unique rule fields must be distinct declared fields")
                continue
            if isinstance(rule, CompareRule):
                if (
                    rule.left not in kinds
                    or rule.right not in kinds
                    or rule.left == rule.right
                    or kinds[rule.left] != kinds[rule.right]
                    or rule.op not in ("eq", "ne")
                    and kinds[rule.left] not in ORDERED_KINDS
                ):
                    raise ValueError("Compare rule must reference compatible distinct fields")
                continue
            if rule.field not in kinds:
                raise ValueError("Rule references an undeclared field")
            kind = kinds[rule.field]
            if isinstance(rule, RangeRule):
                if kind not in ORDERED_KINDS or rule.minimum is None and rule.maximum is None:
                    raise ValueError("Range needs numeric/date fields and at least one bound")
                lo = typed_value(kind, rule.minimum) if rule.minimum is not None else None
                hi = typed_value(kind, rule.maximum) if rule.maximum is not None else None
                if lo is not None and hi is not None and not ordered_le(lo, hi):
                    raise ValueError("Range minimum exceeds maximum")
            elif isinstance(rule, AllowedRule):
                values = [typed_value(kind, value) for value in rule.values]
                if len(set(values)) != len(values):
                    raise ValueError("Allowed values must be distinct")
            elif kind != "string" or rule.minimum > rule.maximum:
                raise ValueError("Length rule requires string and ordered bounds")
        return self


def contract_digest(contract: Contract) -> str:
    payload = json.dumps(
        contract.model_dump(mode="json"), ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def parse_contract(data: bytes) -> Contract:
    """Reject ambiguous JSON before schema validation."""
    if len(data) > MAX_CONTRACT_BYTES:
        raise ValueError("Contract exceeds size limit")
    return Contract.model_validate(
        json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    )
