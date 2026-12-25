<p align="center">
  <img src="docs/images/branding/rowtrellis-logo.svg" alt="RowTrellis" width="420">
</p>

<h3 align="center">Validate. Compare. Approve.</h3>

<p align="center">
  Supplier spreadsheet quality and approval, before the data reaches your business.
</p>

<p align="center">
  <a href="https://github.com/iron-prog/rowtrellis/actions/workflows/ci.yml"><img src="https://github.com/iron-prog/rowtrellis/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <a href="LICENSE">Apache-2.0</a> · <a href="CHANGELOG.md">v0.10.1</a> · <a href="docs/release-readiness.md">Pilot release candidate</a>
</p>

## Why RowTrellis?

Recurring supplier spreadsheets can contain malformed prices, duplicate keys,
missing records or unexpected inventory changes. Manually comparing each new
file with yesterday's spreadsheet makes mistakes hard to detect and decisions
hard to trace.

RowTrellis is a self-hosted workspace for inventory and operations teams. It
turns incoming CSV and XLSX files into typed, validated proposals, shows how they
differ from the last **accepted** dataset, and publishes a new version only
after an authorized reviewer explicitly approves it. Downstream systems can
consume the accepted snapshot as JSON or CSV.

## Product tour

<!-- BEGIN GENERATED SCREENSHOTS -->

![RowTrellis workspace overview with synthetic inventory data](docs/images/screenshots/dashboard.png)

![RowTrellis comparison showing changes in a synthetic delta feed](docs/images/screenshots/comparison.png)

Real browser captures from an isolated synthetic inventory workspace.
[Explore the complete dashboard gallery](docs/screenshots.md).

<!-- END GENERATED SCREENSHOTS -->

## Capabilities

| Capability | What it does |
| --- | --- |
| Spreadsheet ingestion | Bounded CSV/XLSX parsing, worksheet selection, column mapping, typed normalization and original-file SHA-256 |
| Business validation | Versioned data contracts, required/type/range/uniqueness rules, exact severity counts and bounded findings |
| Historical comparison | Added, modified, removed, unchanged and carried records; before/after evidence and projected-state validation |
| Human review | Blocking errors prevent acceptance; warnings require acknowledgement and a note; stale proposals must be refreshed |
| Accepted history | Numbered snapshots, source-row provenance, current head, exact JSON and spreadsheet-oriented CSV export |
| Team access | Invitation-based onboarding, revocable sessions, workspace-scoped administrator, contributor, reviewer and viewer roles |
| Durable processing | PostgreSQL jobs, claim leases, retries, cancellation, worker/scheduler readiness and recurring checks |
| Operations | TLS deployment candidate, health endpoints, aggregate metrics, logical quotas and tested backup/restore procedures |

## From supplier file to accepted data

![Validation, comparison and approval workflow](docs/images/architecture/workflow.svg)

A **full** feed proposes replacement of the accepted dataset; absent records
become removals. A **delta** feed upserts incoming keys and carries omitted
records forward. Neither a successful validation nor a scheduled check
automatically accepts data. Approval rechecks evidence and the current head
before committing a new snapshot.

See the [workflow guide](docs/workflow.md) for failure paths and decision rules.

## Architecture

![RowTrellis system architecture](docs/images/architecture/system.svg)

A modular Python backend shares domain services across the authenticated API,
durable worker and trusted local CLI. PostgreSQL stores business state and the
job queue; a shared file volume retains content-addressed originals. The React
dashboard communicates through a same-origin nginx proxy.

| Layer | Technology |
| --- | --- |
| Web | React, TypeScript, Vite, nginx |
| API and domain | Python, FastAPI, Pydantic, SQLAlchemy |
| Persistence | PostgreSQL 16, Alembic, local file volume |
| Processing | PostgreSQL durable queue, worker, scheduler |
| Operations | Docker Compose, Prometheus, GitHub Actions, uv |

Explore the [architecture](docs/architecture.md), [database ER diagrams](docs/data-model.md)
and [production topology](docs/production.md).

## Quick start — local evaluation

Requires Git and Docker Engine/Desktop with Compose v2. Run on a local machine,
not an internet-facing host. After the repository becomes public it can be
cloned without repository credentials.

```sh
git clone https://github.com/iron-prog/rowtrellis.git
cd rowtrellis
```

Create .env only for a fresh installation (the command refuses to overwrite an
existing file):

```sh
python3 - <<'PY'
from pathlib import Path
import secrets

source = Path(".env.example").read_text()
with Path(".env").open("x") as env:
    env.write(source.replace("replace-with-a-generated-password", secrets.token_hex(24)))
PY
docker compose config --quiet
docker compose up --build -d
docker compose ps -a
```

If port 5432 is already in use, set DATAGUARD_DB_PORT to an available loopback
port such as 55432 in .env before startup. Wait for the migration to exit
successfully and for the API, worker and scheduler to become healthy:

```sh
curl -f http://127.0.0.1:8000/health/ready
curl -f http://127.0.0.1:8080/api/health/processing
```

Open [the local dashboard](http://127.0.0.1:8080) or
[interactive API documentation](http://127.0.0.1:8000/docs).

Provision a fresh demo workspace and initial administrator:

```sh
docker compose exec -T api dataguard invite-customer \
  --workspace-slug pilot-demo --workspace-name "Pilot Demo" \
  --username pilot-admin --display-name "Pilot Administrator"
```

Use the one-time code printed by the CLI privately in **Activate invitation**,
choose a password, then sign in. In **Getting started**, choose the inventory
starter and use the synthetic [example files](examples/README.md) to publish a
contract, upload a feed, validate, compare and explicitly approve a snapshot.
Use separate contributor and reviewer accounts to exercise role boundaries.
See [customer onboarding](docs/customer-onboarding.md).

Stop the stack with `docker compose down` to preserve existing volumes.
Never add `-v` unless deletion of that installation is intended.

## Verification

CI checks locked dependencies, lint/format, static types, backend tests against
PostgreSQL, migrations, frontend tests/build, Compose and deployment smoke
workflows. Evidence and limitations are recorded in
[verification](docs/verification.md) and [release readiness](docs/release-readiness.md).

```sh
./scripts/verify.sh --quick
python3 scripts/verify-docs.py
```

For the full integration suite, configure a separate empty test database as
described in the [developer guide](docs/developer-guide.md). For browser QA and
real screenshots, use the [capture script](docs/screenshots.md).

## Documentation

| Guide | Contents |
| --- | --- |
| [Customer onboarding](docs/customer-onboarding.md) · [Dashboard](docs/dashboard.md) | Setup, roles and daily usage |
| [Architecture](docs/architecture.md) · [Data model](docs/data-model.md) · [Workflow](docs/workflow.md) | Services, relationships and lifecycle |
| [Validation](docs/validation.md) · [Comparison](docs/comparison.md) · [Approval](docs/approval.md) | Domain semantics and invariants |
| [REST API and authorization](docs/auth-api.md) · [Processing](docs/processing.md) | Scoped requests and job reliability |
| [Production runbook](docs/production.md) · [Pilot launch](docs/pilot-launch.md) | Deployment, monitoring, backup/restore and operational checks |
| [Developer guide](docs/developer-guide.md) · [Contributing](CONTRIBUTING.md) | Local setup, CLI and integration tests |
| [Security](SECURITY.md) · [Changelog](CHANGELOG.md) | Trust boundaries, reporting and releases |

## Status and boundaries

RowTrellis v0.10.1 is a self-hosted pilot release candidate, not a hosted service
or a claim of certified or independently audited production security. Workspace
isolation is enforced by the application, not PostgreSQL row-level security.
The database administrator and local installation operator are trusted.
External deployment requires trusted TLS, sufficient capacity, monitoring,
verified recovery and customer-specific release acceptance. No customer data or
credentials belong in the public repository.

RowTrellis was developed under the name DataGuard. The `dataguard` CLI,
`DATAGUARD_*` environment variables, Compose project names and stored database
identities intentionally remain compatible; see [branding](docs/branding.md).

## Contributions welcome

RowTrellis is an open-source project, and contributors of all experience
levels are welcome. We value thoughtful, maintainable improvements over
large changes without a clear user need.

Good areas to contribute include:

- Parser and validation correctness, including spreadsheet edge cases.
- Dashboard accessibility, usability and responsive layouts.
- Test coverage, documentation and reproducible examples.
- Reliability, deployment tooling and performance measurements.

Start by checking the [open issues](https://github.com/iron-prog/rowtrellis/issues)
and discussing your proposed change before implementation. Read the
[contributing guide](CONTRIBUTING.md), use synthetic data, and include tests
for changed behaviour. Report security issues privately through the
[security policy](SECURITY.md).

Maintainer and committer responsibilities are earned through sustained,
reviewed contributions and community trust.

## License

[Apache License 2.0](LICENSE). See [Contributing](CONTRIBUTING.md) and
[Security](SECURITY.md).
