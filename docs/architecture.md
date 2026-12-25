# RowTrellis architecture

![System architecture](images/architecture/system.svg)

See the [database model](data-model.md), [review workflow](workflow.md), and [deployment topology](production.md).

## Decisions

- Modular monolith; Python/FastAPI backend, React/Vite frontend, PostgreSQL 16 and local file volume.
- Single business deployment; use application-layer workspace membership for domain isolation; not a production multi-tenant SaaS claim.
- UUIDs for entity identifiers; timestamps recorded by PostgreSQL; JSONB for evolving rule documents and canonical row data; exact identifiers and decimal strings preserved by the ingest engine.
- Alembic is the sole schema migration path. Readiness checks the database version, not simply TCP connectivity.
- Docker starts the DB, performs a one-shot migration, then starts the API, worker, scheduler and same-origin nginx proxy.

## Schema

| Table | Responsibility |
|---|---|
| workspaces / suppliers / datasets | Organizational ownership and supplier-local dataset slugs |
| contract_versions | Numbered, dataset-scoped rules |
| submissions | Original file metadata, SHA-256, full/delta mode, status and latest validation pointer |
| ingestion_batches | One normalized batch per received submission; mapping, source shape and counts |
| normalized_records | Source row, canonical JSONB values and typed conversion findings |
| validation_summaries | Engine version, contract digest and exact issue totals with retained count |
| validation_runs | Dataset, submission, contract version, optional previous baseline, execution outcome |
| issues | Structured findings with severity and source row |
| comparison_runs | Captured baseline, validation input and contract digests, change totals and projected validation |
| comparison_records | Complete proposed canonical dataset, not accepted history |
| comparison_changes | Bounded old/new change evidence for local review |
| approvals | Final operator decision linked to latest validation and reviewed comparison; warning acknowledgement |
| snapshots / snapshot_records | Immutable numbered accepted versions, parent and comparison links, original source submission/row |
| dataset_heads | Current accepted snapshot, one pointer per dataset |
| audit_events | Operational event trail |
| accounts | Local identities, salted password hashes and login failure counters |
| workspace_members | Per-workspace identity and role |
| auth_sessions | Digests of revocable expiring bearer tokens |
| workspace_invitations | Expiring, revocable, single-use enrollment code digests |
| processing_jobs | Durable intent, claim lease, retry budget, deduplication and result receipt |
| job_schedules | Per-dataset recurring checks, owner, cadence and dispatch status |
| processing_nodes | Worker/scheduler readiness heartbeats |

Composite foreign keys prevent using another dataset's submission, contract, baseline or accepted snapshot. Snapshots reference an explicitly approved run; approvals reference the run result and cannot approve blocked or queued runs. JSONB object/domain checks, unique keys and positive values provide additional database-level guardrails.

The schema is **not** an authorization system and does not independently make all rows immutable. Phase 6 authenticates sessions and authorizes every business request by workspace in the same DB transaction. Phase 5's local service uses submission and dataset locks, verifies the comparison against the current accepted baseline, inserts an immutable approved snapshot and updates the pointer transactionally. Rules for full vs delta feeds determine comparison semantics; a missing row must not imply deletion unless explicitly allowed.

## API today

| Path | Method | Semantic |
|---|---|---|
| /health/live | GET | 200 when the API process responds; no DB call |
| /health/ready | GET | 200 only when the expected migration revision is present; 503 otherwise |

The Phase 7 React frontend consumes the authenticated REST API through the same-origin /api/v1 proxy. Its two additional endpoints return workspace overview counts and a bounded, read-only file preview. The database revision is unchanged. See [API and roles](auth-api.md) and [dashboard architecture](dashboard.md).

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

## Phase 4 comparison

```mermaid
flowchart TD
    A[Validated incoming rows + input digest] --> C[Typed key index and comparison]
    B[Accepted snapshot or explicit preview reference] --> C
    C --> D[Full replacement or delta upsert proposal]
    D --> E[Revalidate entire projected dataset]
    C --> F[Exact counts + retained changes]
    E --> G[Atomic comparison evidence + projected records]
    F --> G
    G --> H[Local JSON report]
```

Comparison has no approval side effects. Baseline selection captures the accepted
head under the dataset lock, or uses an explicitly identified preview. Typed
identity and state digests are stable across row order and decimal scale. A
prospective dataset is revalidated in full so delta merges cannot bypass
cross-row business rules. See [comparison.md](comparison.md). The additive
migration introduces comparison evidence tables and a nullable fingerprint on
existing validation summaries; legacy runs require revalidation before comparison.
Downgrading removes Phase 4 comparison evidence and fingerprints.

## Phase 5 decisions and snapshot promotion

```mermaid
flowchart TD
    A[Explicit reviewer decision on validation/comparison] --> B[Lock submission + check latest validation]
    B --> C{Approve?}
    C -->|Reject with reason| D[Terminal rejection + audit event]
    C -->|Approve| E[Lock dataset; verify head/contract and warning policy]
    E --> F[Recompute reviewed evidence + provenance]
    F --> G[Insert decision and complete immutable snapshot version]
    G --> H[Advance dataset head + accepted status + audit]
    H --> I[Commit atomically]
    D --> I
```

The schema links approved snapshots to exact proposals, previous accepted
versions and source submissions. Both head moves and decision retries are
serialized. The system preserves all accepted versions, and does not allow
direct rewinds through the application. The Phase 5 migration preserves legacy
history without inventing provenance; downgrade refuses to remove real new
decisions. See [approval.md](approval.md).

## Operational boundaries

The upload, authentication, workspace authorization, durable processing and
data-access paths are implemented. Local file storage and logical workspace
quotas are not physical disk quotas or a managed object store. Backups, capacity
planning, recovery drills, retention decisions and customer-specific acceptance
remain operator responsibilities. No third-party AI service is required.

## Phase 6 access boundary

```mermaid
flowchart TD
    A[HTTP client] --> B[Bounded JSON request]
    B --> C[Bearer token digest and account lock]
    C --> D[Membership lookup and workspace lock]
    D --> E[Role and resource ownership check]
    E --> F[Existing business service in same transaction]
    F --> G[Commit or rollback and bounded response]
```

The workspace owns suppliers, which own datasets. All child identifiers are checked
against this lineage, including secondary contract, comparison and snapshot IDs.
Membership mutation takes an exclusive workspace lock; requests take a shared
one and recheck membership after acquiring it. Session revocation and password
changes serialize with account-aware operations. Legacy data is not granted
implicitly to any identity. This is explicit application authorization, not
PostgreSQL row-level security: the local CLI, storage operator and DB role remain
trusted. See [auth-api.md](auth-api.md).

## Phase 8 processing

The same domain services are executed in a separate worker process using durable PostgreSQL jobs. Admission, leases, retries, account/role rechecks and atomic job/domain commits preserve workspace isolation and accepted snapshot semantics. A separate scheduler prepares received submissions for human review. See [processing reliability and operations](processing.md).

## Phase 9 production boundary

The separate production Compose project adds a TLS edge with a restricted
same-origin API proxy, a private database network, dedicated migration owner
and runtime database role, mounted distinct secrets, bounded containers and
authenticated aggregate Prometheus monitoring. Production and development
volumes remain independent. A maintenance backup captures the database and
verified referenced originals; restoration requires fresh isolated volumes and
invalidates restored sessions and process heartbeats. See the
[production runbook](production.md) for operations and limits.

## Phase 10 enrollment and setup boundary

The trusted local operator provisions a fresh workspace and initial administrator
invitation atomically. Scoped admins may issue time-limited invitations for new
installation identities. Only code digests are stored; activation consumes the
code in the same transaction as account and membership creation. Workspace
locks serialize issuance, activation, revocation and membership changes. An
existing username cannot be attached by activation. Codes are not persisted in
browser storage, and restore revokes any remaining unconsumed invitations.

Guided setup creates a supplier/dataset and optional inventory contract in a
single scoped transaction. Progress queries observe existing contract,
submission, validation, comparison and accepted-head evidence rather than
maintaining duplicate mutable checklist state. All data processing uses the
existing validation, durable jobs and explicit decision workflows.
