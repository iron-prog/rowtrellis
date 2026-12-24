# Business validation: contract schema v1

Phase 3 evaluates a **single normalized submission** against one explicitly chosen
immutable contract version. Phase 4 separately compares validated submissions against historical references and validates the proposed dataset. Validation itself does not perform historical comparison, dataset acceptance, approval or deletion. See [comparison.md](comparison.md).

## Contract document

The JSON object has these keys:

| Key | Meaning |
|---|---|
| `schema_version` | Required integer `1` |
| `fields` | 1–128 declarations with unique canonical names, `kind` and optional `required` (default true) |
| `primary_key` | 1–8 distinct declared required fields; composite keys allowed |
| `allow_extra_fields` | Default false; whether the mapping can include additional canonical targets |
| `allow_empty` | Default false; whether a header-only submission can pass |
| `rules` | Up to 64 explicit rules (default empty), at most 4 additional uniqueness rules |

Canonical field kinds are `string`, `integer`, `decimal`, `date`, `boolean`.
Use the same types as the ingestion mapping. Field names and rule IDs are bounded
ASCII identifiers; rule IDs must be unique. Unknown keys and operators are rejected.
Contracts are UTF-8 JSON, at most 256 KiB through the local CLI. Duplicate object keys are rejected.

A field must be present in the mapping even when `required: false`: optionality
permits null **values**, not absence of a mapped column. Extra input headers that
were not mapped do not become contract fields. A mismatched mapping produces
dataset-level errors, not repeated errors for every row.

## Supported rules

Every rule has an `id`, `kind` and optionally `severity` (`error`, `warning`,
`info`; defaults to `error`).

| Kind | Parameters | Behavior |
|---|---|---|
| `range` | `field`, `minimum` and/or `maximum` | Inclusive integer/decimal/date bounds |
| `allowed` | `field`, `values` | 1–100 distinct canonical values; exact membership |
| `length` | `field`, optional `minimum` and `maximum` | Inclusive string length in Unicode code points, 0–32,768 by default |
| `unique` | `fields` | Single or composite uniqueness inside this submission |
| `compare` | `left`, `op`, `right` | Same-kind values; `eq`/`ne` for all kinds, `lt`/`le`/`ge`/`gt` for numbers/dates |

Type rules follow the ingestion contract: integers are signed 64-bit JSON integers,
booleans are JSON booleans (not 0/1), decimals are fixed-point JSON **strings** with
up to 38 digits and 12 fractional places, dates are ISO date strings, and nonblank
text is exact (case, whitespace, leading zeros). Numeric decimal bounds and equality
use exact Decimal comparisons: e.g. `"12.50"` and `"12.500"` are numerically equal.
Rules cannot execute arbitrary Python, shell code, regex or network requests.

See [inventory-contract.json](../examples/inventory-contract.json) for a complete
example. Additional examples:

```json
{"id":"market","kind":"allowed","field":"region","values":["IN","US"]}
```

```json
{"id":"sale-margin","kind":"compare","left":"cost","op":"le","right":"price","severity":"warning"}
```

```json
{"id":"supplier-part","kind":"unique","fields":["region","supplier_part"]}
```

## Evaluation and reports

- Mapping compatibility, required fields, canonical types and primary key uniqueness
  are mandatory **errors**, not configurable warnings.
- Every ingestion conversion finding is a blocking error, including extra mapped
  fields. Its safe conversion code and exact source row survive; the invalid raw
  value is never printed. The failed value is skipped by subsequent business rules
  to avoid cascading findings. Optional null values skip comparison/range/allowed/
  length rules; uniqueness applies only to complete non-null tuples.
- Every row participating in a duplicate key is flagged, including the first. Key
  fields have an explicit type; strings are not numerically coerced, decimals compare
  exactly. No keys are materialized into accepted snapshots yet.
- Every row and rule is evaluated within the ingestion bounds. At most 10,000 detailed
  findings are retained per run, errors first, then warnings, then info. Within a
  severity, schema findings precede canonical type/conversion checks in source order,
  followed by row/rule evaluation order. All finding totals and outcomes include
  omitted findings. A retained sample is not a complete issue list when
  `omitted_issue_count` is positive.
- Any error means `block` / submission `blocked`; otherwise any warning means
  `review` / submission `review`; otherwise `pass` / submission `ready`.
  An info-only run passes. A completed block is a successful engine execution,
  not an operational failure. The CLI exits zero for all completed outcomes; script
  consumers must inspect `outcome`. Failed operations return a safe nonzero error.
- Publishing serializes version allocation with a dataset row lock. Identical latest
  canonical content reuses the latest ID; any change publishes a new version.
  Contract rows cannot be updated/deleted through ordinary SQL under the normal role
  (a DB owner can still alter schema/triggers). Older Phase 1 placeholder documents
  are preserved but must be replaced by publishing a valid version before validation.
- Validation requires the submission and contract to belong to the same dataset.
  A submission row lock serializes concurrent runs. New runs append historical
  evidence and change the submission's current status; each completed report
  remains associated with its own contract, engine version and contract SHA-256.
  Submissions with a final decision or an accepted, rejected or validating state
  cannot be revalidated. The latest-validation pointer is updated atomically with
  the validation report and status. No approval is created. Validation failures roll back the transaction
  rather than persisting a partial run; no background job executor is introduced.
- Stored mapping/row/finding shape and counts are checked before validation;
  malformed staging fails closed. The original checksum is already recorded by
  Phase 2; Phase 3 does not re-read or authenticate the stored original file.
  Database operators and the local filesystem remain trusted.

## CLI

`dataguard publish-contract --dataset-id ID --file contract.json` prints the
contract ID, version, digest and whether a new version was created.
`dataguard validate --submission-id ID --contract-id ID` prints a persisted result
and run ID. `dataguard validation-report --run-id ID` retrieves that result without
re-evaluation. Revalidating with the same contract creates a distinct run with
identical findings for unchanged staging, not an approval or accepted snapshot.

The CLI commands run locally with administrative DB access. Phase 6 also exposes
these operations through the [authenticated workspace-scoped REST API](auth-api.md).
Customer UI and hosted production hardening are not included.
