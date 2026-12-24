# Historical comparison and proposed datasets

Phase 4 compares an explicitly chosen, nonblocked validation run to a historical
baseline, materializes a **proposed** dataset, and validates the complete result.
It does not approve submissions, write accepted snapshots, advance dataset heads
or remove accepted data.

## Baselines

| Selection | Behavior |
|---|---|
| no baseline flag, accepted head exists | Capture current accepted snapshot under the dataset lock |
| no baseline flag, no head, full feed | Initial comparison against an empty dataset |
| no baseline flag, no head, delta feed | Reject: a historical reference is required |
| `--snapshot-id ID` | Explicit accepted snapshot in the same dataset; may be an older snapshot |
| `--reference-id ID` | Explicit same-dataset unapproved comparison proposal with nonblocked projected validation |

Preview references enable testing historical comparison before Phase 5 introduces
approval. They never become accepted, even when their projection passes. The
report captures baseline kind (`initial`, `accepted`, `preview`), baseline ID,
and accepted head ID at the time of comparison. A historical accepted snapshot
may differ from the captured current head. The future approval workflow must
verify a comparison against the *current* accepted head or a genuine initial
comparison with no head, reject preview references for approval, and apply a
review policy before replacing accepted data.

Validation is explicitly bound to the exact normalized rows, source-row locations,
conversion findings, mapping, original SHA-256 metadata and feed mode by a
SHA-256 input fingerprint. An older Phase 3 validation lacks that fingerprint:
revalidate the submission after upgrading. Existing validation reports are not
rewritten. A changed staging value or feed-mode flag requires revalidation, even
when row counts are unchanged. The comparison does not re-read original bytes;
ingestion already recorded the original digest. Database administrators remain trusted.

## Identity and compatibility

A record key is SHA-256 of a deterministic JSON array of primary-key components
(each component records its canonical name, declared type and canonical value).
Primary-key order and exact text are significant: leading zeros, spaces, case and
composite field boundaries are preserved. Decimal values use exact numeric equality
with trailing fractional zeros removed and zero represented as `"0"`; no float
or decimal-context rounding. Dates retain ISO day format; booleans and integers
are distinct declared types. Null or duplicate primary keys are rejected. Digest
keys avoid delimiter ambiguity and support long composite keys, but are **not**
an anonymization guarantee.

All contract-declared fields are compared; allowed extra mapped source fields are
not part of the proposed dataset. The baseline must use a compatible contract:
same declared field names and kinds and same ordered primary key. Changed business
rules and requiredness are allowed, because the entire proposed dataset is validated
under the candidate contract. Renames, field additions/removals, type changes and
primary-key changes require a separate schema-migration policy (not guessed).
Accepted snapshot records must use canonical record keys and a supported contract.
Old placeholder snapshots or malformed references fail closed. The legacy snapshot schema does not carry a materialization digest or originating submission ID for each carried row; accepted snapshot completeness relies on the trusted database/approval workflow. Phase 5 must link each promoted snapshot to its verified comparison and preserve row provenance.

## Feed semantics

| Category | Full feed | Delta feed |
|---|---|---|
| New key | Added | Added |
| Existing key with changed declared fields | Modified | Modified |
| Existing key with equal canonical values | Unchanged | Unchanged |
| Historical key omitted by incoming file | Proposed removal | Carried forward, not removed |

A full feed explicitly represents the complete prospective dataset. A delta is
an upsert of complete contract rows, **not** a partial-field patch. An explicit
null on a nullable field overwrites the prior value; omitted keys are carried.
There are no deletion markers or implicit deletions for delta files. Primary-key
changes appear as remove/add in full mode and add/carry in delta mode. Empty
full files can propose removing all records only if the Phase 3 contract
explicitly permits empty input. No accepted data is deleted by this engine.

The complete projection is validated under the chosen contract (including
carried rows), so a delta that creates a cross-row uniqueness conflict can pass
submission validation and still produce a blocked comparison. Findings use a
deterministic projection ordinal plus record key and available source row;
source-row numbers in different input files can overlap. A carried record's
source row is not necessarily a coordinate in the incoming file.

## Persistence, limits, privacy

- The run stores baseline and projected state digests, input and contract digests,
  all counts, changes per modified field and projected validation evidence.
  State digests use canonical keys and values, not source coordinates or row order.
- Retain up to 10,000 detailed changes, prioritized by proposed removal,
  modification, then addition; within each group sort by key digest. Counts
  include all changes. Field counts cover changed fields of modified records
  only; added/removed records have an empty change-field list.
- Store all proposed records, even where the change sample is capped. Both inputs
  and the resulting dataset must fit 25,000 rows, 500,000 contract cells and
  20 million text characters. A delta that grows the dataset beyond limits is rejected.
- Projected validation uses the Phase 3 severity and issue-retention policy.
  The report exposes projection outcome and full counts, without silently changing
  the submission's Phase 3 status. A blocked projection cannot be used as a preview
  reference. A CLI exit code of zero means comparison executed, not approval.
- The default report contains digests, field names, counts and source coordinates,
  not raw before/after values. Local trusted operators can use `--include-values`
  for retained changes. The database contains private canonical data; reports and
  hashed keys still require access control before customer-facing deployment.
- Evidence, materialization and audit event commit in one transaction. The
  new tables reject ordinary UPDATE/DELETE via triggers. DB owners can alter
  schema, and direct inserts are not an authorization mechanism; preview state
  is rechecked against its digest/count. The design is not tamper-proof.

## CLI

`dataguard compare --run-id VALIDATION_RUN_UUID` selects the accepted head or an
initial full comparison. Specify `--reference-id COMPARISON_UUID` for an explicit
preview chain, or `--snapshot-id SNAPSHOT_UUID` for an older accepted snapshot.
`dataguard comparison-report --comparison-id COMPARISON_UUID` retrieves the report;
append `--include-values` only when needed for trusted local review.

Phase 5 will add human approval/rejection, stale-head protection, accepted snapshot
promotion and atomic pointer movement; Phase 4 deliberately cannot do those things.
