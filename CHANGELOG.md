# Changelog

## 0.10.1 — release-readiness candidate

- Introduce the RowTrellis product identity, shared dashboard logo, favicon,
  and updated customer and operator documentation. Existing runtime identifiers
  and stored data remain compatible.

- Reject ambiguous JSON, including duplicate keys and non-finite numbers, at
  REST and CLI document boundaries.
- Apply transactional logical workspace limits to API and worker data growth,
  with scoped usage reporting, CLI checks and durable job history limits.
- Require background jobs for heavy production HTTP mutations.
- Download verified accepted snapshots as exact JSON or spreadsheet-oriented CSV.
- Cancel unfinished approval intents on restore; add maintenance-only original
  file reconciliation and explicit orphan pruning.
- Generate runtime dependency SBOMs in CI; configure dependency updates.
- Align supported Node versions with the test runner; document remaining pilot gates.

## 0.10.0 — Phase 10

Invitation-based onboarding, guided dataset setup, synthetic starter files,
product overview, pilot launch instructions and end-to-end dashboard checks.

## Earlier phases

Foundation (1), ingestion (2), validation (3), historical comparison (4),
approval and snapshots (5), scoped REST API and sessions (6), customer dashboard
(7), durable processing (8), single-host deployment and recovery (9).
