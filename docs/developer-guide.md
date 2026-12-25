# RowTrellis developer guide

For the product overview and quick start, return to the [README](../README.md). This guide retains the detailed CLI examples and development procedures.

<img src="../frontend/public/brand/rowtrellis-mark.svg" alt="" width="76" height="76" />

**Validate. Compare. Approve.**

Catch supplier data problems before they become business data problems.

RowTrellis is a self-hosted supplier spreadsheet quality and approval platform.
It gives inventory and operations teams a controlled way to validate incoming
CSV/XLSX files, see changes against the last accepted dataset, resolve issues,
and publish a verified version for downstream use.

**Current version:** 0.10.1 — pilot release candidate. Not a hosted service or a
claim of independently audited production readiness.

RowTrellis is the product name previously used as DataGuard during development.
Upgrade existing installations without renaming their database, Compose project,
volumes or CLI. See [branding and upgrade compatibility](branding.md).

## What you can do

- Define versioned data contracts and map supplier columns into typed fields.
- Validate a full or delta feed, detect added, modified and removed records,
  and review warnings and blocking failures.
- Approve an explicit comparison, preserve immutable accepted history and
  export approved rows as exact JSON or spreadsheet-oriented CSV.
- Invite teammates with scoped permissions, monitor durable jobs and schedules,
  and inspect decisions and audit history.

## Architecture

```mermaid
flowchart LR
  A[Supplier CSV / XLSX] --> B[React dashboard]
  B --> C[FastAPI scoped REST API]
  C --> D[(PostgreSQL)]
  C --> E[Durable job queue]
  E --> F[Worker: normalize, validate, compare]
  F --> D
  F --> G[(Content-addressed original files)]
  D --> H[Explicit approval and immutable snapshot]
  H --> I[JSON / CSV export]
  J[Scheduler] --> E
```

**Stack:** Python, FastAPI, PostgreSQL, SQLAlchemy, Alembic, React, TypeScript,
Docker Compose, nginx, Prometheus and GitHub Actions. See
[architecture](architecture.md), [release gates](release-readiness.md)
and [verification](verification.md).

## Start with Docker

Requires Docker Engine/Desktop with Compose v2.

```sh
cp .env.example .env
# Replace POSTGRES_PASSWORD in .env with a strong local value, e.g.:
openssl rand -hex 24
docker compose config --quiet
docker compose up --build -d
docker compose ps
curl -f http://127.0.0.1:8000/health/live
curl -f http://127.0.0.1:8000/health/ready
curl -f http://127.0.0.1:8080/api/health/processing
```

Open http://127.0.0.1:8080 for the customer dashboard and http://127.0.0.1:8000/docs for the interactive REST API. The one-shot `migrate` service must complete successfully before the API, worker and scheduler start. The API is ready only when the database reports exactly the expected migration revision. If it isn't ready, inspect `docker compose logs migrate api db`. Port overrides are in `.env.example`.

Sign in with your existing provisioned RowTrellis username and password. Use the workspace selector to manage suppliers, datasets, contracts, uploads, validation reports, comparisons, approval decisions, snapshot history, members and audit events according to your role. See [the dashboard guide](dashboard.md) for a complete walkthrough and browser smoke test.

Long-running uploads, validation, comparison and approval now use durable background jobs. Open **Jobs** to monitor work, cancel unclaimed jobs or configure recurring validation and comparison schedules as an administrator. Schedules never accept snapshots automatically. For a synthetic end-to-end test, run `python3 scripts/demo-jobs.py --restart-worker` (omit the option when other local jobs are running). See [background processing and operations](processing.md).

Stop without deleting data using `docker compose down`. Do **not** add `-v` unless you intend to delete the local database and files. Changing the Postgres password in `.env` after a named volume is initialized does not automatically change the database role password.

## Customer onboarding (Phase 10)

The trusted installation operator creates a new workspace and a one-time, expiring
administrator invitation. The recipient activates their own account using the
dashboard and chooses their password; no shared initial password or public
registration is required.

```sh
docker compose exec -T api dataguard invite-customer \
  --workspace-slug pilot-demo --workspace-name "Pilot Demo" \
  --username pilot-admin --display-name "Pilot Administrator"
```

The command prints a private activation code once. Send it securely to the intended
recipient, not in logs or public chat. In the dashboard select **Activate
invitation**, then sign in with the chosen password. **Getting started** guides
the customer through the first dataset, contract, full feed, validation,
comparison and explicitly accepted snapshot. Admins may invite new teammates
from Members or grant existing accounts access using the existing controls.
The optional inventory starter includes downloadable synthetic files and example
rules, never auto-uploaded or auto-approved.

The factual product overview is available at `/product` on the same host, with
illustrative data and sign-in access only. It does not collect leads or enable
public registration. See [customer onboarding](customer-onboarding.md), [pilot launch](pilot-launch.md)
and [production runbook](production.md). Verify the customer browser journey
with `python scripts/demo-onboarding.py` from the dashboard QA environment.

## Production deployment candidate

The production stack is separate from the development project and uses fresh volumes. Do not overlay Compose files or reuse development credentials.

```sh
cp .env.production.example .env.production
python3 scripts/production.py init-secrets --self-signed --host localhost
python3 scripts/production.py preflight --host localhost
docker compose --env-file .env.production -f compose.production.yaml up -d --build
curl --fail --cacert production-secrets/tls-cert.pem https://localhost:8443/api/health/processing
```

The local test certificate is not publicly trusted. See the [production runbook](production.md) for real certificate installation, admin provisioning, monitoring, maintenance backups, fresh-target recovery and release gates. Run `./scripts/smoke-production.sh` to test an isolated disposable deployment and restore; it does not operate on development volumes.

## Local development (without application containers)

Python 3.12, uv and Node 22.12+ (or Node 24+) are required. Start a local PostgreSQL 16 database called `dataguard` with a dedicated role; or start only the Compose db service. With a native DB, set the host, port and user as needed. Provide the password in the environment (never commit it).

```sh
cd backend
export DATAGUARD_DB_PASSWORD='YOUR_LOCAL_DB_PASSWORD'
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked uvicorn dataguard.api:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```sh
cd frontend
npm ci
npm run dev
```

The Vite dev server (http://127.0.0.1:5173) proxies `/api/` to the backend. No CORS relaxation is needed. The backend config also accepts `DATAGUARD_DATABASE_URL` as a secret override using the driver `postgresql+psycopg`.

## Ingest a synthetic supplier file

With the Docker services running and the API healthy, copy the sample files into the API container. These CLI ingestion commands are **trusted local administrative commands**. Authenticated HTTP clients use the Phase 6 endpoint instead.

```sh
docker compose cp examples/supplier-inventory.csv api:/tmp/inventory.csv
docker compose cp examples/inventory-mapping.json api:/tmp/mapping.json
DATASET_ID=$(docker compose exec -T api dataguard init-dataset \
  --workspace-slug demo --workspace-name Demo \
  --supplier-name Supplier --dataset-slug inventory --dataset-name Inventory \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["dataset_id"])')
docker compose exec -T api dataguard ingest --dataset-id "$DATASET_ID" \
  --file /tmp/inventory.csv --mapping /tmp/mapping.json --feed-mode full
```

The result contains a submission ID, SHA-256, 4 staged rows, 1 blank row, 1 invalid row, 2 conversion findings, and an unmapped `Note` header. Inspect the stored report:

```sh
docker compose exec -T api dataguard report --submission-id SUBMISSION_UUID
# For synthetic data only, add --include-values to inspect normalized records.
```

For native development, run the equivalent commands with `uv run --locked dataguard` from `backend/` and paths relative to that directory. Use the same DB settings as the API and explicitly configure `DATAGUARD_STORAGE_DIR` if needed.

### Input and mapping contract

- CSV: UTF-8 with optional BOM, comma delimiter, header on the first physical row. Quoted fields may span lines; diagnostics use the record's starting physical line.
- XLSX: header on worksheet row 1; if the workbook has multiple sheets, include its exact name as `"sheet"` in the mapping JSON. Macros and external links are unsupported. Mapping references trimmed, case-sensitive, distinct text headers; every mapped header must exist. Unmapped headers are reported.
- Each mapping entry has `source`, `target`, `kind` (string, integer, decimal, date, boolean), and optional `nullable` (false by default). Duplicate sources or targets are rejected.
- Strings preserve exact nonblank text, including leading zeros and whitespace. Numeric XLSX identifiers are flagged rather than guessed from display formats. Integers are signed 64-bit; decimals are fixed-point JSON strings (up to 38 digits and 12 decimal places); dates use ISO YYYY-MM-DD or Excel date cells; booleans accept true/false or 1/0. Excel numeric cells may already have been rounded by the spreadsheet application; RowTrellis cannot recover lost digits.
- Mapped XLSX formulas and Excel error cells produce findings, never evaluated values. CSV values are treated as literal text; any future spreadsheet export must handle formula injection separately.
- Bounds: 10 MiB source, 25,000 scanned data rows, 256 columns, 500,000 table cells, 32,768 characters per cell, 20 million expanded text characters. XLSX ZIP entries and expanded size are capped at 512 and 80 MiB; parsing uses protected XML and never extracts files.
- Structural errors reject the entire input; row conversion errors are staged as null plus field-level findings. Reports omit normalized values by default. These are conversion findings rather than business validation/approval decisions.
- Original bytes are content-addressed by SHA-256 in the storage volume. Repeated submissions keep distinct provenance while identical bytes share storage. A DB rollback may leave an unreferenced original; automated retention/reconciliation is deferred. Full/delta is only recorded at this stage, not applied to accepted snapshots.

## Validate a submission against a business contract

After ingesting the synthetic CSV above, use the existing dataset ID and the
submission UUID in the ingestion report. Publish the example contract, validate,
then retrieve the saved run.

```sh
docker compose cp examples/inventory-contract.json api:/tmp/contract.json
CONTRACT_ID=$(docker compose exec -T api dataguard publish-contract \
  --dataset-id "$DATASET_ID" --file /tmp/contract.json \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["contract_id"])')
docker compose exec -T api dataguard validate \
  --submission-id SUBMISSION_UUID --contract-id "$CONTRACT_ID"
docker compose exec -T api dataguard validation-report --run-id RUN_UUID
```

For the CSV example, the two conversion errors and negative stock produce exactly
three errors and a `block` outcome. The completed run is persisted; a business
block is **not** a CLI execution failure. Contract versions and run IDs are
explicit, and validation does not approve data or change a snapshot.

See the complete [contract and validation specification](validation.md).

## Compare a new supplier feed

Use a full, nonblocked validation as the first proposed reference (or an existing
accepted snapshot if available). The example files `inventory-baseline.csv`,
`inventory-next-full.csv` and `inventory-next-delta.csv` demonstrate the
difference between full replacement and delta upsert.

```sh
docker compose exec -T api dataguard compare --run-id BASELINE_VALIDATION_UUID
docker compose exec -T api dataguard compare --run-id NEXT_VALIDATION_UUID \
  --reference-id BASELINE_COMPARISON_UUID
docker compose exec -T api dataguard comparison-report --comparison-id COMPARISON_UUID
```

An explicitly named reference is a preview, not an accepted snapshot. The
original Phase 2 example contains errors; use the new valid files for comparisons.
Revalidate any pre-Phase-4 submission to capture its input fingerprint.

See the [historical comparison specification](comparison.md) for a detailed
description of baseline selection, full/delta rules, digests, privacy, and
projection validation. A comparison never changes accepted history by itself.

## Phase 5 approval and snapshot management

After reviewing the comparison, a trusted local operator may issue an explicit
approval or rejection. Approval verifies the latest validation and contract,
compares against the actual accepted head (not a preview), recomputes evidence
and atomically writes the decision, versioned snapshot, original row provenance
and accepted pointer. Rejection is terminal and cannot move the head. Warnings
require acknowledgement and a note; hard errors cannot be overridden.

```sh
docker compose exec -T api dataguard review-queue --dataset-id DATASET_UUID
docker compose exec -T api dataguard approve --comparison-id COMPARISON_UUID --actor operator --note "Reviewed"
docker compose exec -T api dataguard snapshot-history --dataset-id DATASET_UUID
docker compose exec -T api dataguard snapshot-head --dataset-id DATASET_UUID
```

For a complete synthetic demo (fresh dataset; three accepted versions and a rejected stale proposal):

```sh
./scripts/demo-approval.sh
```

See [approval and snapshot management](approval.md) for warning
acknowledgement, rejection, report pagination, stale baseline protection,
migration and explicit restore semantics. The operator identity is self-reported
by a trusted local CLI caller, not authenticated.


## Phase 6 authenticated REST API

The versioned API exposes the ingestion-to-approval workflow. Start with local
operator provisioning (there is no public registration or default account):

```sh
docker compose exec -it api dataguard create-user --username deepak --display-name "Deepak Tiwari"
# Copy account_id from its JSON response; use an existing workspace slug/name to grant access.
docker compose exec -T api dataguard bootstrap-workspace \
  --workspace-slug demo --workspace-name Demo --admin-user-id ACCOUNT_UUID
```

Open http://127.0.0.1:8000/docs, use `POST /v1/auth/login` to obtain a session,
then click **Authorize** and enter the returned access token. Alternatively,
run the complete synthetic HTTP demo (uses separate randomly named accounts and
workspace, logs sessions out, and retains only synthetic history):

```sh
python3 scripts/demo-api.py
```

See [REST API and workspace authorization](auth-api.md) for the API contract,
roles, provisioning, storage/response bounds, authorization and deployment limits.

## Verification

Run `./scripts/verify.sh --quick` from the repository root for a reproducible local check without PostgreSQL, or set the dedicated test URL below and run `./scripts/verify.sh` for the full test suite. Docker smoke tests are separate.

```sh
cd backend
uv sync --locked
uv run --locked ruff check src tests migrations
uv run --locked ruff format --check src tests migrations
uv run --locked mypy
uv run --locked pytest -m 'not postgres'
uv run --locked alembic upgrade head --sql
```

To exercise real PostgreSQL constraints, create an **empty, disposable** PostgreSQL database named exactly `dataguard_test`, with a role that can create/drop objects. The tests run upgrade, downgrade and re-upgrade and leave no application tables. Never aim them at a business database. For example, with a local PostgreSQL server where the development role has database creation permission:

```sh
createdb -h 127.0.0.1 -U dataguard dataguard_test
export DATAGUARD_TEST_DATABASE_URL='postgresql+psycopg://dataguard:YOUR_TEST_PASSWORD@127.0.0.1:5432/dataguard_test'
uv run --locked pytest --cov=dataguard --cov-report=term-missing --cov-fail-under=90
```

With the Compose database running, an alternative from the repository root is:

```sh
docker compose exec -T db createdb -U dataguard dataguard_test
# Use your own .env containing a generated, URL-safe hex password.
set -a; . ./.env; set +a
export DATAGUARD_TEST_DATABASE_URL="postgresql+psycopg://dataguard:$POSTGRES_PASSWORD@127.0.0.1:${DATAGUARD_DB_PORT:-5432}/dataguard_test"
./scripts/verify.sh
unset DATAGUARD_TEST_DATABASE_URL
```

Create the disposable database only once. If it already exists, verify it is empty before testing.

Otherwise integration tests deliberately skip; **CI provides a clean PostgreSQL service and the explicit test URL**.

Frontend:

```sh
cd frontend
npm ci
npm run typecheck
npm test
npm run build
```

## Scope and safety

- Local CLI ingestion, staging, contract publishing, business validation, comparison, approval/rejection and snapshot history are implemented. The same engines are accessible through authenticated workspace-scoped REST endpoints. The interactive dashboard, durable background jobs, separate TLS production deployment candidate and invitation-based customer onboarding are implemented.
- The service and database enforce same-dataset lineage, review rules, atomic snapshot acceptance and forward-only heads for Phase 5 versions. Database administrators remain trusted; Phase 6 adds application-layer authorization; database administrators and the local CLI are trusted.
- Development ports are bound to loopback. The separate production stack also binds to loopback by default; public deployment requires the release gates in the production runbook. Neither stack has undergone independent penetration or load testing.
- See [architecture](architecture.md), [verification](verification.md), [contributing](../CONTRIBUTING.md), and [security](../SECURITY.md).

Apache-2.0. See the [branding compatibility guide](branding.md).
