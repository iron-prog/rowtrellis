# DataGuard architecture

## Decisions

- Modular monolith; Python/FastAPI backend, React/Vite frontend, PostgreSQL 16 and local file volume.
- Single business deployment; use a workspace boundary for future domain isolation, not a multi-tenant SaaS claim.
- UUIDs for entity identifiers; timestamps recorded by PostgreSQL; JSONB for evolving rule documents and canonical row data; exact identifiers and decimal strings preserved by the ingest engine.
- Alembic is the sole schema migration path. Readiness checks the database version, not simply TCP connectivity.
- Docker starts the DB, performs a one-shot migration, then starts the API and same-origin nginx proxy.

## Schema

| Table | Responsibility |
|---|---|
| workspaces / suppliers / datasets | Organizational ownership and supplier-local dataset slugs |
| contract_versions | Numbered, dataset-scoped rules |
| submissions | Original file metadata, SHA-256, full or delta mode |
| ingestion_batches | One normalized batch per received submission; mapping, source shape and counts |
| normalized_records | Source row, canonical JSONB values and typed conversion findings |
| validation_summaries | Engine version, contract digest and exact issue totals with retained count |
| validation_runs | Dataset, submission, contract version, optional previous baseline, execution outcome |
| issues | Structured findings with severity and source row |
| approvals | Individual decision on a succeeded run; blocked outcomes cannot be approved |
| snapshots / snapshot_records | Approved snapshots and keyed canonical data |
| dataset_heads | Current accepted snapshot, one pointer per dataset |
| audit_events | Operational event trail |

Composite foreign keys prevent using another dataset's submission, contract, baseline or accepted snapshot. Snapshots reference an explicitly approved run; approvals reference the run result and cannot approve blocked or queued runs. JSONB object/domain checks, unique keys and positive values provide additional database-level guardrails.

The schema is **not** an authorization system and does not independently make all rows immutable. The future application must authorize access by workspace, preserve the contract-version immutability enforced by the Phase 3 trigger, preserve accepted snapshots, and update heads transactionally. In a future phase, approval must lock the dataset, verify that the validation run still uses its current accepted baseline (or request revalidation), insert an approved snapshot and update the pointer in one transaction. Rules for full vs delta feeds determine comparison semantics; a missing row must not imply deletion unless explicitly allowed.

## API today

| Path | Method | Semantic |
|---|---|---|
| /health/live | GET | 200 when the API process responds; no DB call |
| /health/ready | GET | 200 only when the expected migration revision is present; 503 otherwise |

The frontend uses only the readiness endpoint.

## Phase 2 ingestion pipeline

```mermaid
flowchart TD
    A[Local CSV or XLSX + mapping] --> B[Bounded parser]
    B --> C[Typed normalization + findings]
    C --> D[SHA-256 original storage]
    D --> E[PostgreSQL transaction]
    E --> F[Submission + batch + normalized rows + audit event]
    F --> G[Local JSON report]
```

The mapping is captured with the submission, so reports are reproducible without a mutable global mapping. Staged rows preserve source coordinates and invalid field findings even if a conversion fails. The original is written, file-fsynced and atomically linked before the DB transaction commits; DB errors can leave a content-addressed orphan rather than a committed submission with missing bytes. File/DB crash recovery, directory durability and backups still require an operational design. No snapshots, validation runs or approved records are created by ingestion.

## Phase 3 validation

```mermaid
flowchart TD
    A[Immutable selected contract version] --> C[Pure rule evaluation]
    B[Normalized batch and source rows] --> C
    C --> D[Complete severity counts + bounded findings]
    D --> E[Atomic PostgreSQL transaction]
    E --> F[Run + summary + issues + audit + submission state]
    F --> G[Persisted local JSON report]
```

Contract publishing allocates versions under a dataset lock and a database trigger
rejects direct contract UPDATE/DELETE. The engine is stateless, uses typed values
without coercion, and checks primary and extra unique keys across all staged rows.
It executes only the declared rule types. The service verifies staged metadata,
serializes validation with a submission row lock and saves the run, summary, retained
issues, audit event and status atomically. All severity counts include omitted
findings. The migration adds the summary table and trigger without rewriting existing
Phase 1/2 data. Downgrading Phase 3 drops its summaries and immutability trigger;
do not downgrade a live installation casually.

See [validation.md](validation.md) for the contract, outcome and resource semantics.

## Remaining decisions

Phase 4 will introduce historical comparison and full/delta semantics. Auth, secure uploads, storage retention/reconciliation, task processing, and data access endpoints are deliberately absent. We will add a worker only when real processing time and operational needs justify it. No third-party AI or cloud data transmission is needed for this core.
