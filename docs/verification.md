# Phase 1 verification record — 2026-12-24

Checks executed in an isolated Linux workspace. Actual customer data was neither required nor used.

| Check | Result |
|---|---|
| Backend locked install | Pass — Python 3.12.16, uv 0.13.15 |
| Ruff lint and formatting | Pass |
| mypy strict (5 source files) | Pass |
| pytest | 41 passed, 19 foundation + 22 PostgreSQL cases, no skips |
| Backend coverage | 100% of 182 measured statements and 10 branches in the current foundation (not future functionality) |
| PostgreSQL integration | Pass on temporary native PostgreSQL 16.2, password-authenticated loopback |
| Alembic upgrade/downgrade/re-upgrade and check | Pass; no new upgrade operations detected |
| Alembic offline SQL | Pass |
| Live API + Vite proxy | HTTP 200 for liveness, readiness, proxied readiness and status HTML |
| npm ci after lockfile change | Pass — Node 24.24.0 |
| TypeScript type checking | Pass |
| Vitest | 6 passed using 5.1.2 |
| Vite production build | Pass |
| Python dependency audit | No known vulnerabilities/adverse statuses reported by uv audit (experimental command) |
| npm audit | Initial dev-runner advisories fixed by upgrading Vitest; final audit reported 0 known vulnerabilities |
| Compose configuration | Pass — official Compose v5.8.1 config --quiet |
| GitHub workflow static lint | Pass — actionlint 1.7.12 |
| Verification script syntax | Pass — bash -n |

PostgreSQL integration cases include invalid file metadata, JSON rule shape, duplicate contract versions, invalid source rows, duplicate record keys, blocked/queued run approval rejection, cross-dataset references, approvals before snapshots, referenced run-result consistency, real readiness before/after migration, readiness during a held schema lock, and a full accepted-snapshot lineage.

The Docker daemon is not available in this workspace; **Docker image builds, runtime Compose restart/persistence checks and the GitHub Actions hosted job have not been executed.** The committed workflow includes a Compose build, HTTP smoke and restart job that can exercise these once pushed. Before moving on, run Docker locally or in CI and investigate any failures. Image and action major tags are not digest-pinned; the Python and npm dependencies are locked.

No customer-facing data functionality, authentication, full approval transaction, or upload storage mechanism has been implemented yet. Coverage and dependency audit findings describe the narrow foundation and current known advisories only, not production readiness or a security guarantee.

# Phase 2 verification record — 2026-12-24

The full `scripts/verify.sh` succeeded against native PostgreSQL 16.2 and Python 3.12.16. Synthetic data only.

| Check | Result |
|---|---|
| Locked backend install, Ruff lint and formatting, strict mypy | Pass (12 source files type checked) |
| Backend tests | 135 passed, 0 skipped (107 non-PostgreSQL, 28 real PostgreSQL) |
| Backend branch-aware coverage | 97.61% of 712 measured statements and 210 branches; 90% CI threshold passed |
| Additive migration | Upgrade from Phase 1 with existing records, downgrade/re-upgrade in disposable DB, ORM schema check, offline SQL: pass |
| Real CLI CSV ingestion | Four staged rows, one blank row, one invalid row, two findings, one unmapped header; report retrieved separately matches ingestion report byte for byte |
| Real CLI XLSX ingestion | Two staged rows, one formula finding, explicit captured worksheet and delta mode |
| Integrity | Stored original SHA-256 matches both source files; leading-zero identifier and decimal scale preserved; rollback and retry tested |
| Frontend | npm ci, typecheck, all six Vitest tests, Vite production build: pass |
| CI configuration | Compose config, actionlint and shell syntax: pass |

Tests also cover malformed and non-UTF-8 CSV, quoting/source line tracking, input size/row/column/text limits, malformed/unsafe XLSX archives, false worksheet dimensions, sheet selection, strict mapping, formula/error values, duplicate submission storage, JSONB constraints and transaction rollback.

The Docker daemon is unavailable in this verification workspace. Docker runtime, the new Compose ingestion smoke step and GitHub-hosted CI remain to be run on the user's machine or GitHub. No Phase 2 dependency vulnerability audit or untrusted-upload penetration test is claimed. No customer-facing API, production access control, business validation rules, background workers, approval or data-retention automation have been implemented.

# Phase 3 verification record — 2026-12-24

The full `scripts/verify.sh` passed after the Phase 3 changes, with real PostgreSQL
16.2 and Python 3.12.16, plus native CLI smoke tests on the existing Phase 2 DB.

| Check | Result |
|---|---|
| Locked backend install, Ruff lint and formatting, strict mypy | Pass (16 source files type checked) |
| Backend tests | 244 passed, 0 skipped (195 non-PostgreSQL, 49 real PostgreSQL) |
| Branch-aware coverage | 98.44% of 1,143 statements and 394 branches; 90% threshold passed |
| Versioned contracts | Strict schema, duplicate JSON keys, incompatible types, invalid ranges, immutable SQL trigger, idempotent publication, concurrent version allocation: pass |
| Row rules and severity | Required/optional, exact decimal, integer/boolean/date/text, range, membership, length, composite keys, all six cross-field operators, null and error behavior: pass |
| Validation transaction | Cross-dataset rejection, legacy contract handling, submission state guards, audit, persisted history, concurrent validation, rollback and retry, corrupt staging rejection: pass |
| Migration | Existing Phase 1/2 data preserved; old ingestion report byte-for-byte identical after upgrade; round-trip in disposable DB, offline SQL, ORM schema check: pass |
| Actual CLI outcomes | Block: 3 errors, 0 warnings; review: 0 errors, 1 warning; pass: 0 errors, 0 warnings. Repeated publication reused ID; saved report matched original exactly |
| Frontend | npm ci, typecheck, 6 Vitest tests and production build: pass |
| CI config | Compose config, actionlint and shell syntax: pass |

Additional pure-engine stress check: synthetic 25,000 rows × 20 integer fields =
500,000 cells, 60 failing lower-bound rules and 4 failing uniqueness rules on
non-key fields (64 rules). The primary key was unique. Exact result: 1,600,000
errors counted, 10,000 detailed issues retained, outcome block. In this isolated
Linux run, validation took 5.71 seconds and peak Python-process RSS was 56.0 MiB.
This is one core-engine observation, not a service latency or production throughput
guarantee; database I/O and original file parsing were not timed.

No new third-party dependency was added. The Docker daemon is unavailable in
this workspace; Docker image runtime and hosted CI, including restart/report
persistence, need local or CI execution. No new dependency security audit or
production security assessment is claimed. Phase 4 history/comparison, approval
workflow and browser/customer-facing auth remain intentionally out of scope.

# Phase 4 verification record — 2026-12-24

Tests were executed with the locked Python dependencies, native PostgreSQL 16.2,
and synthetic data. No existing user database was modified.

| Check | Result |
|---|---|
| Locked backend install, Ruff lint and formatting, strict mypy | Pass (20 source files type checked) |
| Backend tests | 284 passed, 0 skipped (219 non-PostgreSQL, 65 real PostgreSQL) |
| Branch-aware coverage | 98.78% of 1,468 statements and 492 branches; 90% threshold passed |
| Pure comparison | Exact decimal and typed composite keys, row-order independence, full/delta, null replacement, declared-field projection, schema compatibility and resource limits: pass |
| Database integration | Initial/accepted/older/preview baseline selection, cross-dataset denial, stale and legacy validation guards, projected uniqueness/requiredness, immutable evidence, corrupt baseline detection, concurrency, rollback and bounded details: pass |
| Additive migration | Existing Phase 3 reports/rows preserved, pre-upgrade validation fingerprints remain null and require fresh validation, round trip on disposable DB, offline SQL and ORM consistency: pass |

Separate pure-engine stress check: two disjoint inputs, each 25,000 rows and 20
integer fields (1,000,000 total cells). Full comparison correctly counted 25,000
additions and 25,000 removals, retained 10,000 detailed changes, and produced
25,000 proposed rows. Projected validation passed. The same two inputs in delta
mode exceeded the limit and were rejected. One isolated Linux process measured
8.59s including indexing, comparison, state digest check and oversized-delta
rejection (5.00s indexing), peak process RSS 82.6 MiB. This is an observation
of pure-engine behavior, not a service throughput guarantee or a database benchmark.

No new third-party dependencies. The Docker daemon is unavailable in the
verification workspace; the image runtime and hosted GitHub CI must be verified
on the user's machine or infrastructure. The project remains local-only; no
production security audit, acceptance policy or approval workflow is claimed.

Final full verification (`scripts/verify.sh`, full mode) also passed frontend
TypeScript, all 6 Vitest tests and the Vite production build. Native CLI smoke
using the example inventory feeds verified initial (3 additions), full (1
addition, 1 modification, 1 removal, 1 unchanged) and delta (1 addition, 1
modification, 2 carried) comparisons; all projected outcomes passed. Report
retrieval matched the persisted default report, and explicit value disclosure
returned the expected detailed evidence. An existing Phase 3 report was
preserved byte for byte on upgrade, and a legacy passing run was rejected
until revalidation. Compose configuration, actionlint and shell syntax passed.

# Phase 5 verification record — 2026-12-24

The full verification script used the locked Python and frontend dependencies and
a dedicated native PostgreSQL 16.2 test DB with synthetic records. The Phase 4
application data used for migration and smoke testing was also synthetic.

| Check | Result |
|---|---|
| Locked dependencies, Ruff lint/format, strict mypy | Pass; 23 source files type checked |
| Full backend suite | 320 tests passed, 0 skipped (230 non-PostgreSQL, 90 real PostgreSQL) |
| Branch-aware coverage | 98.52% over 1,702 statements and 592 branches; required 90% passed |
| New approval modules | 95% service, 100% snapshot history/queue (branch-aware rounded reports) |
| Existing Phase 4 comparison and validation | Regression suite passed |
| Decision workflow | Initial approval, terminal rejection, blocked validation/projection, warning and note acknowledgement, stale head/contract/latest validation, preview denial, exact retry: passed |
| Persistence | Full/delta versions, carried row origins, allowed empty replacement, 501-row batches, audit actor, pagination, digest integrity, DB lineage constraints: passed |
| Atomicity | Injected audit failure rolled back approval, all snapshot records, head and submission state; successful retry: passed |
| Concurrency | Identical approvals share one decision; different candidates only one accepted; rejection racing approval results in one terminal decision: passed |
| Migration | Unambiguous latest-validation backfill; ambiguous pre-upgrade runs require revalidation; schema/ORM check, migration round trip, offline upgrade SQL, old Phase 4 comparison preserved byte for byte: passed |
| Frontend | TypeScript, 6 Vitest tests and production build passed |
| Compose/CI | Compose config, actionlint and shell syntax passed |

No new third-party dependency was introduced. The Docker daemon is unavailable
in this workspace, so the hosted GitHub workflow and Docker image runtime must
still be verified on the user's machine or CI. No production authentication,
authorization, security audit, operational retention or disaster-recovery
guarantee is claimed.

Final native CLI smoke ran the exact `scripts/demo-approval.sh` workflow against
the upgraded Phase 4 database. It verified three accepted versions (3, 4 and 3
records), denied the preview and stale approvals, rejected the stale candidate
without moving the head, preserved original row provenance, matched the
idempotent decision report and retrieved the same head and decision byte for byte
after a native PostgreSQL restart.

A separate fresh native PostgreSQL stress database used 25,000 source records
and four contract fields. Initial comparison retained 10,000 of 25,000 exact
change details. Initial approval materialized all 25,000 rows in 11.09s including
recomputation, database insertion and transaction commit. A one-record delta
then promoted a second full 25,000-row snapshot in 15.34s, with 24,999 original
source-submission links and one new origin. Both snapshots passed digest/count
verification; peak Python-process RSS was 140.6 MiB (not database memory).
These are observations from one synthetic Linux run, not throughput or latency
guarantees; ingestion and original comparison creation are outside the reported
approval times. Attempting to downgrade the stress database to Phase 4 failed
as intended; its schema revision stayed at 0005, preserving decision history.

## Phase 6 — REST API and workspace isolation

Verified against Python 3.12 and real PostgreSQL 16.2 in the local Linux test
environment:

- 339 backend tests passed, including 94 real-PostgreSQL cases; total branch-aware
  coverage was 95.58% (minimum required: 90%). Authentication service coverage
  rounded to 93%, HTTP route coverage to 95%, scope resolution to 97%.
- The REST integration scenarios exercise expiring and revoked sessions, account
  lockout and password reset/change, disabled identities, cross-workspace UUID
  access, foreign relationships, same-workspace cross-dataset references, role
  separation, immediate grant/revocation, last-admin protection, concurrent role
  removal, approval actor attribution, full and delta acceptance, rejection and
  original file download. The request guard tests malformed lengths, compression,
  unsupported content types, oversized/chunked requests, and redacted errors.
- Ruff lint/format, strict mypy (29 source files), schema metadata consistency,
  full Alembic upgrade/downgrade/re-upgrade tests, and offline SQL generation passed.
- Frontend typecheck, 6 tests and production build passed. Actionlint, Compose
  config validation, and shell syntax checks passed. The Docker daemon was not
  available here; CI and the local Docker smoke script are provided to verify the
  actual container and nginx deployment.
- A live Uvicorn HTTP smoke test using the native Phase 6 demo returned
  `status: pass` and `snapshot_version: 2`. It confirmed 401/403/404,
  full and delta promotion, server-derived reviewer identity, membership
  removal, and logout revocation. This was real TCP HTTP, not the ASGI
  test client.
- Upgraded the existing Phase 5 demonstration database from 0005 to 0006.
  The CLI head and complete snapshot history JSON were byte-identical before
  and after migration; Alembic reported no metadata differences. Downgrading
  after provisioning users failed as intended and readiness remained 0.6.0.

## Phase 7 — interactive customer dashboard

- All 340 backend tests passed against real PostgreSQL 16.2 and Python
  3.12.16; branch-aware coverage was 95.81% (90% required).
  The new PostgreSQL test checks exact empty and populated workspace
  counts, cross-workspace and role denial, CSV/XLSX inspection including
  multiple worksheets, unknown and invalid sheets, and no staging during
  inspection. The existing ingestion, validation, comparison, approval,
  snapshot, authentication, authorization and migration suites still pass.
- Ruff lint and format, strict mypy (29 source files), and offline Alembic
  SQL generation passed. The schema remains 0006.
- Frontend: 27 tests across four test files, TypeScript typecheck, and Vite
  production build passed. Tests cover exact data transport, query scoping,
  role capability mapping, file bounds, column mapping/import, safe error
  handling, and server-rendered component structure/role visibility.
- The expanded synthetic REST smoke workflow passed against native
  Uvicorn and PostgreSQL through the production Vite preview proxy; it
  published two accepted snapshots and verified 401/403/404, membership
  removal, session revocation, read-only file preview and scoped overview counts using real HTTP.
- The browser smoke script's generated two-sheet XLSX fixture was parsed
  successfully by the actual ingestion parser. Its Python syntax and CI
  YAML parse checks passed.
- Browser E2E and visual verification remain pending: the installed
  Chromium launcher pointed to a missing executable, and downloading
  Playwright's Chromium returned HTTP 403 in this environment. No browser
  interaction, screenshot, or mobile-layout success is claimed. The
  reproducible browser smoke test is wired into the Docker Compose CI job
  and documented for local execution. The Docker daemon was not available,
  so nginx container execution and its new static CSP are also pending.

## Phase 8 — asynchronous processing and operational reliability

- 350 backend tests passed in the full PostgreSQL suite; 11 additional
  operational lifecycle tests passed separately (361 backend tests in total).
  Combined branch-aware coverage was 94.60%, exceeding the 90% CI gate.

- Real PostgreSQL 16.2 integration tests exercise idempotent requests, queue
  capacity, delayed jobs, queued cancellation, concurrent claims, expired
  leases and fencing, retry budget exhaustion, transactional rollback,
  revoked authorization, full/delta snapshot approval, recurring schedule
  coalescing, scope isolation and processing readiness. An independent OS
  subprocess deliberately exits after domain writes and before commit;
  PostgreSQL rolls back those writes and another claim completes the job
  with only one committed submission.
- The native Uvicorn/worker/scheduler smoke passed through the production Vite
  preview proxy: eight completed jobs, two cancelled future jobs, two accepted
  versions, explicit reviewer authorization and a scheduled blocked submission
  that did not change the accepted head. The earlier synchronous API smoke
  passed unchanged. A second asynchronous smoke passed after stopping and
  restarting the real PostgreSQL server (readiness returned 503 during the
  outage) and stopping/restarting the worker process.
- An existing schema 0006 database upgraded to 0007; all four existing
  snapshots, 14 accepted records, four approvals and two dataset heads
  had identical complete row fingerprints before and after. Alembic check
  found no schema/model differences. Downgrading after 20 job records were
  created refused as intended and preserved the revision and job count.
- Frontend: 34 tests across five files, TypeScript check and production
  Vite build passed, including stable request key replay, polling, cancellation
  permissions, terminal failure and abort-on-navigation. Ruff, strict mypy,
  offline Alembic SQL, UV lock check, Python smoke syntax and Compose/CI YAML
  parsing passed.
- Docker was unavailable in this execution environment. The installed backend
  environment was used; a fresh offline dependency rebuild was blocked by
  missing cached Hatchling build dependencies. Docker/nginx and the extended
  Chromium browser smoke remain to be verified on the user's local stack or
  CI. Phase 7's prior local browser verification is not claimed for the
  new Jobs and Schedules pages. CI runs the asynchronous smoke with an
  actual Compose worker stop/start, repeats it after a DB restart, and
  exercises the extended dashboard browser smoke.

## Phase 9 — production hardening, deployment and monitoring

- Full native PostgreSQL regression: 392 backend tests passed, 93.32%
  branch-aware coverage (90% required). Frontend: 34 tests, TypeScript check
  and production Vite build passed. Ruff and strict mypy passed.
- Native production-mode API, worker and scheduler processed the synthetic
  full/delta lifecycle with explicit approval, two accepted snapshots, eight
  successful jobs and two cancellations. Metrics authentication and disabled
  docs were checked. Actual PostgreSQL runtime credentials were denied schema
  creation, migration-marker writes and assumption of the migration owner.
- Native PostgreSQL dump/restore into a separate initialized database with
  fresh credentials matched complete-row fingerprints for snapshots, snapshot
  records, approvals, dataset heads, jobs and submissions. File archive
  handling, manifest integrity/tampering and production configuration guardrails
  have dedicated tests.
- The schema remains revision 0007. No destructive migration or development
  volume changes are required.
- Docker was unavailable in this verification environment. The native service
  drill is not a Docker/nginx/Prometheus end-to-end result. Run the new
  `scripts/smoke-production.sh` on Docker or CI to validate the actual edge,
  monitoring and recovery orchestration. The online dependency audit and real
  host TLS/firewall, alert delivery, image security and load/penetration tests
  are separate release gates. See [production runbook](production.md).

## Phase 10 — customer onboarding and pilot launch

- Full native PostgreSQL regression: 409 backend tests passed, 92.56%
  branch-aware coverage (90% required). A focused recheck of the final
  onboarding, authentication and foundation code passed 51 tests, including
  the 17 new onboarding cases. Ruff lint/format and strict mypy passed.
- Onboarding covers expiring, single-use codes, simultaneous redemption,
  revocation/reissue, rollback, identity conflicts, disabled/demoted issuers,
  workspace and role isolation, and transactional dataset setup. The additive
  0007 → 0008 upgrade preserves existing workspace, membership and audit
  records. Onboarding progress follows the actual staged/validated/compared
  submission and explicitly accepted snapshot, including durable job processing.
- Frontend: 40 tests across six files, TypeScript check and production Vite
  build passed. The browser journey covers activation, invitations, starter
  downloads, distinct contributor/reviewer accounts, first acceptance and
  mobile layout; it is included in Compose CI and must pass on the local stack.
- Native production-mode PostgreSQL drill verified restricted DDL and owner
  privileges, operator enrollment, replay denial, a first explicitly approved
  snapshot, cross-workspace denial, metrics authorization and disabled docs.
  Real PostgreSQL dump/archive/restore into a separate target via the production
  backup/restore routines preserved the accepted head and original upload bytes;
  pending invitations and existing sessions were invalidated after recovery.
- Docker is unavailable and the installed Chromium path lacks the browser
  executable in the verification environment. No new Docker/nginx/Prometheus or
  interactive browser pass is claimed. Run the actual production smoke and both
  dashboard browser scripts locally or in CI. Tests used the installed Python
  environment rather than a fresh online dependency installation; the Phase 10
  lockfile change only bumps the editable project version, preserving local
  dependency corrections. Verify a fresh locked build before release.
- The product page is informational; enrollment is invitation-only. No public
  registration, automated billing, email dispatch, or live customer deployment
  was performed. See the [pilot launch checklist](pilot-launch.md) for go/no-go
  requirements before admitting real customer data.

## 0.10.1 release-readiness verification

Run in a disposable Linux workspace with synthetic fixtures and native
PostgreSQL 16.2, not customer data.

| Check | Result |
|---|---|
| Strict Ruff lint/format and mypy | Pass |
| uv lock consistency (offline) | Pass; package version only changed in the lock |
| Alembic offline SQL generation | Pass; migration head unchanged |
| TypeScript / Vite build | Pass |
| Frontend Vitest | 40 passed |
| Backend pytest / PostgreSQL | 421 passed, no skips; 93.09% statement/branch coverage (90% required) |
| Native CLI | Synthetic ingest, contract publish, validate, compare and approve pass |
| Native HTTP demo | Pass; authenticated full/delta approval, role denial, isolation, session revocation |
| Native worker and scheduler demo | Pass; 8 succeeded, 2 cancelled, accepted head version 2 |
| Dependency inventories | CycloneDX Python and frontend generation pass locally |
| YAML and shell syntax | Pass; quota configuration shared by API, worker and scheduler |
| Patch replay | Clean Phase 10 tree replay matches staged tree |

The workspace had an existing dependency environment; the native HTTP and jobs
demo used offline/no-sync mode after a dependency-sync invocation did not
complete. A fresh locked download, public advisory checks, remote GitHub Actions,
Docker TLS/image/recovery drill and real Chromium UI download/onboarding smoke
remain to be run. The Chromium launcher was present but its browser binary was
not available. No external security certification, public deployment or real
customer data was involved.

## RowTrellis identity update (0.10.1)

Scope: product naming and presentation, no data model or API contract changes.

- TypeScript check, 41 frontend tests, and production Vite build passed using
  the installed npm dependencies; all installed lockfile package versions match.
- Ruff lint/format, strict mypy, and offline uv lock consistency passed.
- Full OpenAPI comparison with the pre-rebrand release showed identical paths
  and schemas (51 paths) after normalizing only the product title. Offline
  migration SQL was byte-for-byte identical, and revision 0008 is unchanged.
- The native API and jobs demos passed against disposable PostgreSQL, including
  authenticated full/delta history, tenant and role isolation, session
  revocation, eight successful jobs and two cancellations. The built frontend
  served the exact SVG favicon with the image MIME type.
- Mark SVG and horizontal lockup contain only static vector elements and text;
  the 1120×264 PNG is a raster export of the lockup. The white primary-action
  text on deep teal has a calculated contrast ratio of 5.47:1.
- CI syntax and development Compose configuration validated. Browser acceptance
  tests now include the visible logo, image decoding, favicon URL and MIME type,
  public product page, and mobile dashboard/login appearance.

The native checks used the existing Python environment because an offline
locked dependency installation could not download a missing wheel. The
installed annotated-types is 0.8.0 versus 0.9.0 in the lockfile. Docker and an
actual Chromium browser executable are not available in this verification
environment. The original verification records above are historical; rerun
the full locked build, Docker and both browser smoke scripts locally and in
CI before public release. No public deployment or legal brand clearance
is implied.
