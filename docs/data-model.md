# Database model

Generated from the SQLAlchemy ORM: **25 tables**. Alembic migrations
remain the authoritative deployed schema history.

Arrows run from referencing (child) tables to referenced (parent) tables.
Each box lists its primary key; multiple foreign keys to the same table are
combined and counted per edge. Cross-group references are listed in the
complete inventory below; the diagrams are not an exhaustive column listing.
Composite foreign keys are shown as ordered column tuples in the inventory.
Nullability, CHECK constraints, unique indexes, and migration-only triggers
must be reviewed in the source and migrations, not inferred from these views.

## Ingestion and validation

![Ingestion and validation ER diagram](images/architecture/er-ingestion.svg)

## Review, provenance and accepted history

![Review, provenance and accepted history ER diagram](images/architecture/er-history.svg)

## Access, audit and durable processing

![Access, audit and durable processing ER diagram](images/architecture/er-access-jobs.svg)

## Complete foreign key inventory

| Table (primary key) | Foreign key → referenced columns |
| --- | --- |
| `accounts (id)` | — |
| `approvals (id)` | `(comparison_id, validation_run_id, projection_outcome)` → `comparison_runs(id, validation_run_id, projection_outcome)`; `(submission_id, validation_run_id)` → `validation_runs(submission_id, id)`; `(validation_run_id, run_status, run_outcome)` → `validation_runs(id, status, outcome)` |
| `audit_events (id)` | `(workspace_id)` → `workspaces(id)` |
| `auth_sessions (id)` | `(account_id)` → `accounts(id)` |
| `comparison_changes (comparison_id, ordinal)` | `(comparison_id)` → `comparison_runs(id)` |
| `comparison_records (comparison_id, record_key)` | `(comparison_id)` → `comparison_runs(id)` |
| `comparison_runs (id)` | `(dataset_id)` → `datasets(id)`; `(dataset_id, baseline_snapshot_id)` → `snapshots(dataset_id, id)`; `(dataset_id, head_snapshot_id)` → `snapshots(dataset_id, id)`; `(dataset_id, reference_comparison_id)` → `comparison_runs(dataset_id, id)`; `(dataset_id, validation_run_id)` → `validation_runs(dataset_id, id)` |
| `contract_versions (id)` | `(dataset_id)` → `datasets(id)` |
| `dataset_heads (dataset_id)` | `(dataset_id)` → `datasets(id)`; `(dataset_id, snapshot_id)` → `snapshots(dataset_id, id)` |
| `datasets (id)` | `(supplier_id)` → `suppliers(id)` |
| `ingestion_batches (submission_id)` | `(submission_id)` → `submissions(id)` |
| `issues (id)` | `(validation_run_id)` → `validation_runs(id)` |
| `job_schedules (id)` | `(dataset_id)` → `datasets(id)`; `(owner_id)` → `accounts(id)`; `(workspace_id)` → `workspaces(id)` |
| `normalized_records (submission_id, source_row)` | `(submission_id)` → `ingestion_batches(submission_id)` |
| `processing_jobs (id)` | `(dataset_id)` → `datasets(id)`; `(dataset_id, target_contract_id)` → `contract_versions(dataset_id, id)`; `(dataset_id, target_submission_id)` → `submissions(dataset_id, id)`; `(owner_id)` → `accounts(id)`; `(workspace_id)` → `workspaces(id)`; `(workspace_id, dataset_id, schedule_id)` → `job_schedules(workspace_id, dataset_id, id)` |
| `processing_nodes (id)` | — |
| `snapshot_records (snapshot_id, record_key)` | `(dataset_id, snapshot_id)` → `snapshots(dataset_id, id)`; `(dataset_id, source_submission_id)` → `submissions(dataset_id, id)`; `(snapshot_id)` → `snapshots(id)`; `(source_submission_id, source_row)` → `normalized_records(submission_id, source_row)` |
| `snapshots (id)` | `(dataset_id)` → `datasets(id)`; `(dataset_id, parent_snapshot_id)` → `snapshots(dataset_id, id)`; `(dataset_id, validation_run_id)` → `validation_runs(dataset_id, id)`; `(validation_run_id, approval_decision)` → `approvals(validation_run_id, decision)`; `(validation_run_id, comparison_id, approval_decision)` → `approvals(validation_run_id, comparison_id, decision)` |
| `submissions (id)` | `(dataset_id)` → `datasets(id)`; `(id, latest_validation_run_id)` → `validation_runs(submission_id, id)` |
| `suppliers (id)` | `(workspace_id)` → `workspaces(id)` |
| `validation_runs (id)` | `(dataset_id)` → `datasets(id)`; `(dataset_id, baseline_snapshot_id)` → `snapshots(dataset_id, id)`; `(dataset_id, contract_version_id)` → `contract_versions(dataset_id, id)`; `(dataset_id, submission_id)` → `submissions(dataset_id, id)` |
| `validation_summaries (validation_run_id)` | `(validation_run_id)` → `validation_runs(id)` |
| `workspace_invitations (id)` | `(accepted_account_id)` → `accounts(id)`; `(issuer_id)` → `accounts(id)`; `(workspace_id)` → `workspaces(id)` |
| `workspace_members (workspace_id, account_id)` | `(account_id)` → `accounts(id)`; `(workspace_id)` → `workspaces(id)` |
| `workspaces (id)` | — |

## Regenerate

From the repository root:

```sh
(cd backend && uv run --locked python ../scripts/generate-data-model.py)
python3 scripts/render-diagrams.py
```

Use `--check` on the generator in CI to detect schema drift.
