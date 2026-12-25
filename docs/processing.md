# Phase 8: Durable background processing

RowTrellis 0.8.0 introduces a PostgreSQL-backed queue, one or more independent
workers, recurring dataset schedules and service health monitoring. There is no
Redis, broker or external task service to install. The Phase 6 synchronous REST
API and trusted local CLI remain compatible. The Phase 7 dashboard now queues
file ingestion, validation, comparison and explicitly confirmed approvals;
file preview and rejection remain synchronous.

## Run and monitor

From the existing repository root, retain your current `.env` and database
volume:

```sh
docker compose up -d --build
docker compose ps -a
curl -f http://127.0.0.1:8000/health/ready
curl -f http://127.0.0.1:8080/api/health/processing
docker compose logs --tail=50 worker scheduler
```

The migration job should exit 0; the DB, API, worker and scheduler should be
healthy. An unavailable worker or scheduler does not make the ordinary REST
API unavailable. Processing readiness is 503 until both have fresh database
heartbeats. On local development, increase parallel processing with
`docker compose up -d --scale worker=2`. The worker shares the original file
volume with the API. The scheduler does not read file contents.

The dashboard's **Jobs** page shows queue totals, overdue due time, live node
counts, individual attempts, sanitized failures, cancellation, results and
dataset links. A browser navigation or logout stops the UI's polling, not
the durable job. Before repeating an ambiguous request, check Jobs.
A terminal failed job can be retried with a new explicit request after
fixing its cause. Cancellation is only permitted while queued, not while
executing. A blocked validation is a successful processing job with a
business outcome of `block`, never an accepted snapshot.

## REST contract

All paths below are relative to `/v1/workspaces/{workspace_id}` and use the
existing bearer session authorization. All job identifiers are UUIDs.

| Method | Path | Purpose |
|---|---|---|
| POST | /jobs | Admit a durable request; HTTP 202 even on replay |
| GET | /jobs | Paginated, optionally filter by status |
| GET | /jobs/summary | Workspace totals and global processing node counts |
| GET | /jobs/{job_id} | Scoped status and safe result |
| POST | /jobs/{job_id}/cancel | Cancel a queued request |
| GET | /schedules | Paginated dataset schedules |
| PUT | /datasets/{dataset_id}/schedule | Create, update or pause recurring checks (admin only) |

Example body for a one-time validation and comparison job:

```json
{
  "request_id": "a7cac5bc-0211-4a8e-849a-fa4d6bcdf952",
  "task": {
    "kind": "process",
    "submission_id": "11111111-1111-4111-8111-111111111111",
    "contract_id": "22222222-2222-4222-8222-222222222222"
  }
}
```

Replace sample UUIDs with actual resource IDs and generate a unique request
UUID for each intended operation. For a delayed request, add a timezone-aware
`run_at` up to 30 days in the future. Supported tasks:

- `ingest`: dataset_id, filename, file_base64, mapping, feed_mode.
- `validate`: submission_id, contract_id.
- `compare`: run_id, optional snapshot_id **or** reference_id.
- `process`: submission_id, contract_id; atomically validates and compares
  if validation permits.
- `approve`: comparison_id, optional note, acknowledge_warnings. Only an
  authorized reviewer/admin can explicitly enqueue it; `run_at` is forbidden.

Reposting the same workspace request ID, actor, task and due timestamp returns
the same job even after completion. Different contents or actor return 409.
A full queue returns 429. Returned metadata never includes raw job payloads,
upload bytes or lease tokens. Results include IDs to retrieve the existing
evidence endpoints, and outcomes where applicable. Do not invent a
new ID merely because an earlier HTTP response was lost.

The same Phase 6 roles apply at admission **and** execution, with scoped
resource validation both times. Only eligible owners or administrators may
cancel queued jobs. Logging out revokes the session, not an already authorized
intent. Removal of membership, loss of required role or disabling the account
before execution prevents business changes. A started transaction serializes
against revocation as in the synchronous API.

## Recurring schedules

Administrators can choose a dataset, interval (1–10,080 minutes), optional
first run, and enabled status from Jobs → Schedules:

```json
{"interval_minutes": 60, "enabled": true}
```

There is one schedule per dataset; saving updates it and restarts its cadence
from the requested first run (or now). At each due tick the scheduler picks at
most one oldest `received` submission and the latest published contract,
then enqueues `process`. It does not upload or fetch supplier files and never
automatically approves or rejects. A missed interval is coalesced into one
tick and the next time advances on the original cadence. A pending/running
job from that schedule prevents overlap. If no eligible submission or
contract exists, the tick is recorded; capacity pressure defers to the next
interval. A failed/cancelled scheduled submission/contract pair is not
automatically requeued forever; manually retry or publish a new contract.
A revoked schedule owner pauses the schedule. Pausing prevents future
dispatch, not completion of already queued work.

## Transaction and failure model

```mermaid
flowchart TD
  A[Authenticated request or due schedule] --> B[Durable queued job]
  B --> C[Claim row with SKIP LOCKED and lease]
  C --> D[Lock job row and check live permissions]
  D --> E[Business transaction]
  E -->|commit| F[Succeeded plus result in same commit]
  E -->|retryable failure or lost lease| G[Rollback and backoff]
  G -->|attempts remain| B
  G -->|exhausted| H[Failed]
  E -->|permanent failure| H
  B -->|authorized cancellation| I[Cancelled]
```

PostgreSQL `FOR UPDATE SKIP LOCKED` allows independent claimers. A claim is
committed separately; the worker then holds its row lock for the entire
business transaction, checks its unexpired lease token, and commits the
domain writes, success result and audit record together. Another worker
cannot steal an expired claim while its transaction still holds the row
lock. If a process dies, PostgreSQL rolls back that transaction, and a
subsequent worker recovers the expired claim. A stale worker cannot complete
a newer claim. This is retryable at-least-once execution with a single
committed business effect per job, not an exactly-once guarantee across
arbitrary external systems. The original content-addressed file store is
idempotent by SHA-256; a rollback may leave an unreferenced file.

Transient DB/network/storage failures are retried within the attempt budget
with bounded exponential delay; domain conflicts, validation request errors
and revoked authorization fail without repeated retries. Worker and scheduler
reconnect after temporary database failures. Each daemon publishes a heartbeat
every five seconds; heartbeats older than 30 seconds are excluded; scheduler
prunes node records older than seven days. Graceful shutdown stops claiming
new work and completes or releases the current transaction; a forced kill
uses the same recovery path. Node heartbeat is process reachability, not a
guarantee that every job is making progress.

Default configuration (existing `.env` does not need changes):
- 20 pending/running jobs per workspace, 100 globally; up to 100 schedules
  per workspace. Uploads remain limited to 10 MiB. Pending bytes are durable
  DB data and cleared alongside payloads on terminal state.
- 3 attempts, 60-second claim lease, 1-second polling interval, 5-second lock
  timeout and 120-second **per SQL statement** timeout; limits are configurable
  through `DATAGUARD_JOB_*` in `.env.example`. The lease is not a hard
  execution deadline while the worker owns the transaction lock.
- Job audit records and terminal result metadata are retained. Clearing bytes
  is logical deletion, not secure erasure from MVCC pages, WAL or backups.

The migration is additive (0006 → 0007). It refuses downgrade when job or
schedule history exists, to protect durable work; do not drop production
tables or volumes to downgrade. Phase 8 is still a local-development MVP:
before real customer data, independently review security, introduce dedicated
worker resource isolation and DB least privilege, quotas and retention,
backup/restore, metrics/alerting and load tests. Do not expose the stack
publicly yet.

## Verification

```sh
# From repository root, Docker running
python3 scripts/demo-jobs.py --restart-worker
python3 scripts/demo-api.py
# Existing Playwright virtualenv from Phase 7:
.dashboard-qa/bin/python scripts/demo-dashboard.py --screenshots /tmp/dataguard-ui
```

The first test creates a new synthetic workspace, stops/starts the local
Compose worker once to check a queued job survives, and exercises scheduled
and immediate processing, queued cancellation, idempotent replay, full/delta
history, authorization, and no automatic approval. Omit `--restart-worker`
if other local work is running. The smoke tests create synthetic workspaces,
users and history; they do not delete existing data. The browser test also
checks job history and schedule management. CI repeats these checks with
disposable PostgreSQL, Compose, and Chromium.

The backend suite includes real PostgreSQL contention and recovery tests,
including an OS subprocess exiting after domain writes but before committing.
Run all tests only with an explicitly disposable `dataguard_test` database
using the existing verification instructions.
