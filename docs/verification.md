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
