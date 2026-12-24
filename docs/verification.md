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
