# DataGuard — Phase 1

DataGuard is a working name for a self-hosted supplier data validation and approval platform. Phase 1 is the **foundation**, not a finished data quality product. It includes a versioned PostgreSQL schema, a minimal FastAPI readiness API, a React status page, locked dependencies, Docker Compose and CI.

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
```

Open http://127.0.0.1:8080 for the status page and http://127.0.0.1:8000/docs for the health API. The one-shot `migrate` service must complete successfully before the API starts. The API is ready only when the database reports exactly the expected migration revision. If it isn't ready, inspect `docker compose logs migrate api db`. Port overrides are in `.env.example`.

Stop without deleting data using `docker compose down`. Do **not** add `-v` unless you intend to delete the local database and files. Changing the Postgres password in `.env` after a named volume is initialized does not automatically change the database role password.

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

- No business-data endpoints, upload pipeline, authentication, role management, schedulers, or approval service are implemented yet.
- The schema enforces same-dataset lineage and basic result/approval integrity; future service code must enforce lifecycle transitions, version immutability, and atomic acceptance.
- Ports are bound to loopback; do not expose this development stack directly to the public internet or use it for real customer data yet.
- See [architecture](docs/architecture.md), [verification](docs/verification.md), [contributing](CONTRIBUTING.md), and [security](SECURITY.md).

Apache-2.0. The project name is provisional.
