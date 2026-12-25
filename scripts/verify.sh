#!/usr/bin/env bash
# Run the same project checks as CI; require explicit test DB for full verification.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

if [[ "${1:-}" == "--quick" ]]; then
  mode=quick
elif [[ $# -eq 0 && -n "${DATAGUARD_TEST_DATABASE_URL:-}" ]]; then
  mode=full
else
  printf 'Usage: set DATAGUARD_TEST_DATABASE_URL to an empty dataguard_test DB, or use %s --quick (skips DB tests).\n' "$0" >&2
  exit 2
fi

(
  cd backend
  uv sync --locked
  uv run --locked ruff check src tests migrations
  uv run --locked ruff format --check src tests migrations
  uv run --locked mypy
  uv run --locked python ../scripts/generate-data-model.py --check
  if [[ "$mode" == full ]]; then
    uv run --locked pytest --cov=dataguard --cov-report=term-missing --cov-fail-under=90
  else
    uv run --locked pytest -m 'not postgres'
  fi
  uv run --locked alembic upgrade head --sql >/dev/null
)
(
  cd frontend
  npm ci
  npm run typecheck
  npm test
  npm run build
)
python3 scripts/verify-docs.py
python3 -m unittest discover -s scripts -p test_docs.py
printf 'RowTrellis checks passed (%s mode; Docker runtime smoke is separate).\n' "$mode"
