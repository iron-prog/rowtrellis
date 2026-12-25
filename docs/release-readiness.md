# Release readiness — 0.10.1

This is a **pilot candidate**, not a commercial production certification.

## Changes and invariants

- REST rejects duplicate object keys (even nested or escaped duplicates),
  non-finite numbers and malformed UTF-8 before framework parsing; CLI contract
  and mapping files share the same strict decoder. Error responses never echo
  the request body.
- Business writes serialize per workspace using a transaction-scoped advisory
  lock. Growth beyond a configured cap rolls back together with domain changes,
  including head movements. Queue admissions serialize independently and retain
  idempotent replay. A quota failure is terminal for that job. Existing
  over-limit history is neither deleted nor rewritten.
- In production, direct HTTP ingestion, validation, comparison and approval
  return `409 async_required` after authorization; submit a durable job instead.
  Preview is synchronous, read-only and bounded by existing upload limits.
- `GET /v1/workspaces/{workspace_id}/usage` provides the following logical
  counters. All API/worker/scheduler processes must use the same configuration.

| Environment setting | Default | Meaning |
| --- | ---: | --- |
| DATAGUARD_WORKSPACE_MAX_SOURCE_BYTES | 268435456 | Sum of committed submission byte lengths, including repeated references |
| DATAGUARD_WORKSPACE_MAX_RETAINED_ROWS | 250000 | Staged rows, validation findings, projected rows and retained changes/findings, accepted snapshot rows |
| DATAGUARD_WORKSPACE_MAX_ARTIFACTS | 2000 | Suppliers, datasets, contracts, submissions, validation/comparison runs and snapshots |
| DATAGUARD_WORKSPACE_MAX_JOBS | 5000 | All retained processing job records, including terminal ones |

These counters do not measure PostgreSQL/TOAST bytes, WAL, backup storage,
queued upload bytes, audit/invitation/account growth or unreferenced originals.
Pending jobs and per-file size are separately bounded. Trusted local bootstrap
and direct SQL are operator capabilities outside customer quota enforcement.
There is no automatic immutable-history deletion or retention expiry.
Raise limits only after measuring resource headroom; isolate first customers
in separate deployments until independent tenancy and load testing.

## Accepted snapshot interchange

`GET /v1/workspaces/{workspace_id}/snapshots/{snapshot_id}/export?format=json`
(or `csv`) requires workspace read access and re-verifies the approved contract,
record keys, row count and state digest. Legacy or corrupt materializations
are refused. Each response has the snapshot version, approved state SHA-256
and export-byte SHA-256 headers. JSON is deterministic and preserves normalized
integer digits, decimal strings, nulls and metadata. Do not parse large integer
values through a JavaScript Number for exact interchange.

CSV columns use contract field order; every non-null string field begins with
an apostrophe to reduce spreadsheet formula interpretation and preserve text
identifiers. CSV is not a lossless interchange contract: a spreadsheet may
coerce or round numeric values and nulls become empty cells. Use JSON for
exact downstream integration. Downloads larger than 64 MiB are refused.
All row pages continue to check the complete snapshot digest; this is a known
performance tradeoff, not an O(page-size) read guarantee.

## Before a public GitHub release

- [ ] Rebuild the committed tree from a fresh clone; run the complete backend
  and frontend suites and all hosted CI jobs.
- [ ] Inspect the whole Git history for secrets/private files, and review
  LICENSE, SECURITY and dependency notices. Do not commit `.env*` containing
  credentials, original files, database backups or customer screenshots.
- [ ] Review dependency audits, generated SBOMs and dependency-update PRs;
  verify action commits, pin image digests for the target architecture and
  scan the actual built images. Dependency SBOMs are not full image SBOMs.
- [ ] Make a demo video/screenshots using synthetic inventory and show the
  full approval workflow. Publish only factual feature and test claims.
- [ ] Complete domain and trademark availability checks for the RowTrellis
  identity before commercial launch; the visual rebrand is not legal clearance.

## Before any real customer data

- [ ] Independently review auth, authorization/tenant isolation, parser limits,
  resource exhaustion, secrets handling and backup/restore.
- [ ] Measure ingest, comparison, snapshot paging/export and concurrency using
  a representative synthetic workload; establish safe host/volume limits.
- [ ] Deploy a separate staging instance with provider-managed HTTPS or a
  publicly trusted certificate. Run smoke and a real isolated recovery drill.
- [ ] Configure private backups, retention, alert routing, disk monitoring
  and recovery objectives. Cancel old approval intent and reconcile access
  before admitting traffic after restoration.
- [ ] Agree with the pilot customer on data scope, retention, verified
  handoff/export and offboarding/deletion process. For the first pilots use
  dedicated deployments; no automated immutable-history deletion exists.
- [ ] Establish a named operator, support channel and rollback plan. Start
  with synthetic or non-sensitive data, then one opted-in pilot.

Do not make production, compliance, uptime or security guarantees from a
green unit test suite alone.


## Public repository documentation gate

- Run `python3 scripts/verify-docs.py --release` after
  [capturing actual synthetic screenshots](capture-screenshots.md).
- Review each screenshot for legibility and absence of credentials/customer
  data, confirm the [ER inventory](data-model.md) matches the ORM, and review
  the system, workflow and production diagrams.
- Review the staged changes and scan repository history for secrets before
  changing visibility. A public repository and a pilot deployment are separate
  decisions.
