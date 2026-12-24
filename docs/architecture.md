# Phase 1 architecture

## Decisions

- Modular monolith; Python/FastAPI backend, React/Vite frontend, PostgreSQL 16 and local file volume.
- Single business deployment; use a workspace boundary for future domain isolation, not a multi-tenant SaaS claim.
- UUIDs for entity identifiers; timestamps recorded by PostgreSQL; JSONB for evolving rule documents and canonical row data; exact identifiers and decimal strings preserved when the ingest engine is added.
- Alembic is the sole schema migration path. Readiness checks the database version, not simply TCP connectivity.
- Docker starts the DB, performs a one-shot migration, then starts the API and same-origin nginx proxy.

## Schema

| Table | Responsibility |
|---|---|
| workspaces / suppliers / datasets | Organizational ownership and supplier-local dataset slugs |
| contract_versions | Numbered, dataset-scoped rules |
| submissions | Original file metadata, SHA-256, full or delta mode |
| validation_runs | Dataset, submission, contract version, optional previous baseline, execution outcome |
| issues | Structured findings with severity and source row |
| approvals | Individual decision on a succeeded run; blocked outcomes cannot be approved |
| snapshots / snapshot_records | Approved snapshots and keyed canonical data |
| dataset_heads | Current accepted snapshot, one pointer per dataset |
| audit_events | Operational event trail |

Composite foreign keys prevent using another dataset's submission, contract, baseline or accepted snapshot. Snapshots reference an explicitly approved run; approvals reference the run result and cannot approve blocked or queued runs. JSONB object/domain checks, unique keys and positive values provide additional database-level guardrails.

The schema is **not** an authorization system and does not independently make all rows immutable. The future application must authorize access by workspace, refuse editing previously used contract versions, preserve accepted snapshots, and update heads transactionally. In Phase 2+, approval must lock the dataset, verify that the validation run still uses its current accepted baseline (or request revalidation), insert an approved snapshot and update the pointer in one transaction. Rules for full vs delta feeds determine comparison semantics; a missing row must not imply deletion unless explicitly allowed.

## API today

| Path | Method | Semantic |
|---|---|---|
| /health/live | GET | 200 when the API process responds; no DB call |
| /health/ready | GET | 200 only when the expected migration revision is present; 503 otherwise |

The frontend uses only the readiness endpoint.

## Deferred decisions

Phase 2 will specify bounded file parsing, column mapping and provenance; it will add limits of 10 MB and 25,000 rows initially, preserve leading zeros and values exactly, and reject unsupported/ambiguous file formats and formula exports. Auth, secure uploads, storage retention, task processing, and data access endpoints are deliberately absent. We will add a worker only when real processing time and operational needs justify it. No third-party AI or cloud data transmission is needed for this core.
