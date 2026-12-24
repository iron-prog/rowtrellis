# Approval decisions and accepted snapshot management

Phase 5 is a **local, synchronous operator workflow**. Validation and comparison
remain read-only with respect to accepted history. A named human operator must
explicitly approve a particular comparison or reject a particular submission.
In the Phase 5 CLI, the operator name is supplied by a trusted caller and is not
a verified identity. Phase 6 REST requests instead derive the actor from the
authenticated reviewer or admin session; see [auth-api.md](auth-api.md). Neither
path provides an electronic signature.

## State machine and blocking rules

| Submission state | Meaning | Allowed decision |
|---|---|---|
| Received / validating / failed | No completed reviewable result | Neither |
| Blocked | Latest validation contains hard errors | Reject the validation run, with reason |
| Ready | Latest validation passes | Approve only a valid current-baseline comparison; or reject |
| Review | Latest validation has warnings | Approve with explicit warning acknowledgement and note, or reject |
| Accepted | Final approval and complete accepted snapshot | No new decision or revalidation |
| Rejected | Final rejection | No new decision or revalidation |

Projected validation may be stricter than the standalone submission. A pass
submission whose projected delta dataset fails a uniqueness rule is not
approvable. A warning in either result needs `--acknowledge-warnings` and a
nonempty note. A blocked result cannot be overridden. A warning-free proposal
does not accept a warning acknowledgement. Rejection never writes snapshots or
moves the head; rejection of a stale/preview comparison is allowed if it points
to the latest validation, because it only closes that submission. It requires
a reason. A correction must be ingested as a new submission.

Both decisions require a printable operator name (1–160 characters). Notes
are trimmed, limited to 2,000 characters and rejected if blank or containing
unsupported control characters. They appear in local decision reports, not audit
details. Never put credentials or unnecessary customer data in review notes.

## Safe promotion

The caller's single PostgreSQL transaction does the following:

1. Lock the submission and read its explicitly recorded latest validation ID.
   Revalidation and decisions on the same submission serialize. An exact retry
   (same decision, target, actor, note and warning acknowledgement) returns the
   existing result without writing again, even after the head has advanced.
   Different requests against the finalized submission fail.
2. Acquire a dataset row lock shared by comparison creation, contract publication
   and approval. Check the comparison targets the current accepted snapshot and
   captured that exact head; initial approval requires no head and a full feed.
   An explicitly older accepted snapshot or any preview comparison is not
   promotable. Publish a new comparison against the real head if necessary.
3. Require the latest published contract, matching engine versions and exact
   validation input fingerprint. Re-read normalized rows, recompute the
   comparison, check baseline and projected digests, verify full proposed records
   including source coordinates, exact aggregate counts, projected validation
   and retained before/after evidence. Fail closed on drift or mismatch.
4. Insert an immutable decision (one per submission), snapshot metadata linked
   to the approved comparison, and every proposed record in bounded chunks.
   Version 1 has no parent; later versions point to the prior accepted snapshot.
5. Insert or move the current head once, update submission state, and append
   the operator-attributed audit event. Commit everything or roll back everything.

The same dataset lock prevents two conflicting promotions from both winning.
One wins, the other fails stale and can be recomputed (unless it is the same
exact decision retry). The lock mode permits unrelated foreign-key checks.
The database adds scoped FKs, unique submission/decision and version constraints,
snapshot/decision linkage, match checks for inserted snapshot rows, immutability
triggers for Phase 5 evidence and a forward-only head trigger which verifies
the parent, comparison baseline and materialized row count. Direct database
owner operations remain trusted and can bypass protections; this is not tamper
proof. The current deployment is not an authorization boundary.

## Snapshot storage and history

Each accepted version retains its complete canonical dataset. A snapshot refers
to the exact reviewed comparison, validation, contract and decision. Its
content digest and row count come from that immutable comparison.

- Full feeds create replacement snapshots; prior snapshots remain readable.
- Delta feeds materialize complete rows. Incoming records use their own
  submission and source row as provenance, including unchanged incoming values.
  Omitted keys carry both historical values and original submission/row linkage.
- Empty full feeds may create a zero-row accepted version only when the published
  contract permits empty datasets; prior records are still retained in history.
- Metadata is returned by default. Explicit raw row retrieval is paginated by
  canonical SHA-256 record key (1–1,000 rows per page). A snapshot report recomputes
  its content digest and count before returning; history lists stored summaries
  and does not reread every historical record.
- The review queue and snapshot history use bounded offset pagination
  (1–100 items; offset 0–100,000). They are live views; concurrently inserted
  data can move page boundaries. Snapshot records are immutable so keyset
  pagination within one accepted snapshot is stable.
- There is no destructive rollback or direct head rewind. To restore old business
  contents, obtain the appropriate source data, ingest a new full feed, validate
  against the current contract, compare to the current head, and approve it as a
  new version. Automatic file export/restore and retention are not implemented.

## CLI

See `dataguard COMMAND --help` for arguments. All commands return JSON;
service errors go to stderr and return exit code 1. An executed validation or
comparison can report a blocked result with exit code zero; approval cannot
succeed when any hard rule blocks it.

```sh
dataguard review-queue --dataset-id DATASET_UUID
dataguard comparison-report --comparison-id COMPARISON_UUID --include-values
dataguard approve --comparison-id COMPARISON_UUID --actor "Operator" --note "Reviewed supplier feed"
dataguard approve --comparison-id WARNING_COMPARISON_UUID --actor "Operator" --acknowledge-warnings --note "Reviewed warning and accepted its consequence"
dataguard reject --comparison-id COMPARISON_UUID --actor "Operator" --note "Supplier data must be corrected"
dataguard reject --run-id BLOCKED_RUN_UUID --actor "Operator" --note "Hard validation errors"
dataguard decision-report --decision-id DECISION_UUID
dataguard snapshot-head --dataset-id DATASET_UUID
dataguard snapshot-history --dataset-id DATASET_UUID
dataguard snapshot-report --snapshot-id SNAPSHOT_UUID
dataguard snapshot-report --snapshot-id SNAPSHOT_UUID --include-values --limit 100
# Use next_after_key from the previous response for the next immutable page.
dataguard snapshot-report --snapshot-id SNAPSHOT_UUID --include-values --limit 100 --after-key RECORD_KEY
```

With the Compose stack running, prefix these with `docker compose exec -T api`.
For a repeatable end-to-end run that uses only a **new synthetic dataset**:

```sh
./scripts/demo-approval.sh
```

The demo prints the location of its private local JSON reports. It creates three
accepted versions, proves that preview and stale promotions fail, rejects the old
full proposal, preserves carried row lineage, and verifies retrievable decisions
and history. The script can also run against an explicitly configured native
local test database with `DATAGUARD_DEMO_NATIVE=1` and the installed CLI in PATH.

## Migration and compatibility

Migration 0005 adds a latest-validation pointer, terminal rejected state,
decision linkage and snapshot provenance/version fields to existing tables.
It backfills a pointer only when exactly one completed validation exists
for a submission; older multiple-run histories have no reliable ordering and
require fresh validation. Phase 4 reports are unchanged and a single valid
pre-upgrade initial comparison can be approved after upgrade. Phase 4 preview
references must be recomputed against a real accepted head.

Pre-Phase-5 placeholder approvals/snapshots remain readable as legacy entries.
They are not given invented version numbers, digests or provenance. The service
refuses promotion from a legacy accepted head; reconcile trusted data explicitly
before adopting Phase 5 there. Downgrade 0005 refuses to strip existing Phase 5
decisions/snapshot history. Take backups and plan any recovery; do not reset a
live database. Integration tests use a separate disposable database.

Phase 6 must implement authenticated actor identity, workspace-scoped access,
roles, and authorized endpoints before inviting real customers. No browser
approval controls, outbound notifications, supplier portal, retention jobs,
external delivery, or additional dependency was introduced in Phase 5.
