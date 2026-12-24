#!/usr/bin/env bash
# Synthetic-only demo: writes a new dataset, never changes an existing dataset.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ $# -gt 1 ]]; then
  echo "Usage: $0 [new-report-directory]" >&2
  exit 2
fi
if [[ $# -eq 1 ]]; then
  mkdir -- "$1"
  out=$(cd "$1" && pwd)
else
  out=$(mktemp -d "${TMPDIR:-/tmp}/dataguard-approval.XXXXXX")
fi
suffix=$(python3 -c 'from uuid import uuid4; print(uuid4().hex[:12])')
files=(inventory-contract.json inventory-mapping.json inventory-baseline.csv inventory-next-full.csv inventory-next-delta.csv)
if [[ "${DATAGUARD_DEMO_NATIVE:-0}" == 1 ]]; then
  inputs="$PWD/examples"
  dg() { dataguard "$@"; }
else
  inputs="/tmp/dataguard-approval-$suffix"
  docker compose exec -T api mkdir -p "$inputs"
  for file in "${files[@]}"; do
    docker compose cp "examples/$file" "api:$inputs/$file"
  done
  dg() { docker compose exec -T api dataguard "$@"; }
fi
field() {
  python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1" "$2"
}
expect_error() {
  local code="$1" dest="$2"
  shift 2
  if dg "$@" > "$dest.stdout" 2> "$dest"; then
    echo "Expected rejection with $code" >&2
    exit 1
  fi
  test "$(field "$dest" error)" = "$code"
}
dg init-dataset --workspace-slug phase5-demo --workspace-name "Phase 5 Demo" \
  --supplier-name "Synthetic Supplier" --dataset-slug "approval-$suffix" \
  --dataset-name "Synthetic Inventory" > "$out/dataset.json"
dataset=$(field "$out/dataset.json" dataset_id)
dg publish-contract --dataset-id "$dataset" --file "$inputs/inventory-contract.json" > "$out/contract.json"
contract=$(field "$out/contract.json" contract_id)
make_proposal() {
  local name="$1" file="$2" mode="$3" submission run
  dg ingest --dataset-id "$dataset" --file "$inputs/$file" --mapping "$inputs/inventory-mapping.json" \
    --feed-mode "$mode" > "$out/$name-ingestion.json"
  submission=$(field "$out/$name-ingestion.json" submission_id)
  dg validate --submission-id "$submission" --contract-id "$contract" > "$out/$name-validation.json"
  test "$(field "$out/$name-validation.json" outcome)" = pass
  run=$(field "$out/$name-validation.json" validation_run_id)
  dg compare --run-id "$run" > "$out/$name-comparison.json"
}
make_proposal base inventory-baseline.csv full
base=$(field "$out/base-comparison.json" comparison_id)
base_run=$(field "$out/base-validation.json" validation_run_id)
dg review-queue --dataset-id "$dataset" > "$out/pending.json"
dg compare --run-id "$base_run" --reference-id "$base" > "$out/preview.json"
preview=$(field "$out/preview.json" comparison_id)
expect_error preview_not_approvable "$out/preview-error.json" approve --comparison-id "$preview" --actor demo-reviewer
dg approve --comparison-id "$base" --actor demo-reviewer --note "Initial inventory reviewed" > "$out/base-decision.json"
first=$(field "$out/base-decision.json" snapshot_id)
dg snapshot-report --snapshot-id "$first" --include-values > "$out/first.json"

make_proposal full inventory-next-full.csv full
make_proposal delta inventory-next-delta.csv delta
full=$(field "$out/full-comparison.json" comparison_id)
delta=$(field "$out/delta-comparison.json" comparison_id)
dg approve --comparison-id "$delta" --actor demo-reviewer --note "Delta reviewed" > "$out/delta-decision.json"
second=$(field "$out/delta-decision.json" snapshot_id)
dg snapshot-report --snapshot-id "$second" --include-values > "$out/second.json"
expect_error stale_baseline "$out/stale-error.json" approve --comparison-id "$full" --actor demo-reviewer
dg reject --comparison-id "$full" --actor demo-reviewer --note "Historical comparison is stale; resubmit current feed" > "$out/full-rejection.json"
dg snapshot-head --dataset-id "$dataset" > "$out/after-rejection.json"

make_proposal refreshed inventory-next-full.csv full
refreshed=$(field "$out/refreshed-comparison.json" comparison_id)
dg approve --comparison-id "$refreshed" --actor demo-reviewer --note "Refreshed full feed reviewed" > "$out/refreshed-decision.json"
third=$(field "$out/refreshed-decision.json" snapshot_id)
dg snapshot-report --snapshot-id "$third" --include-values > "$out/third.json"
dg snapshot-history --dataset-id "$dataset" > "$out/history.json"
dg snapshot-head --dataset-id "$dataset" > "$out/head.json"
dg review-queue --dataset-id "$dataset" > "$out/final-queue.json"
dg approve --comparison-id "$base" --actor demo-reviewer --note "Initial inventory reviewed" > "$out/base-retry.json"
cmp "$out/base-decision.json" "$out/base-retry.json"
dg decision-report --decision-id "$(field "$out/delta-decision.json" decision_id)" > "$out/delta-retrieved.json"
cmp "$out/delta-decision.json" "$out/delta-retrieved.json"

python3 - "$out" <<'PY'
import json
import sys
from pathlib import Path
p = Path(sys.argv[1])
def read(name):
    return json.loads((p / (name + ".json")).read_text())
assert read("full-comparison")["counts"] == dict(added=1, modified=1, removed=1, unchanged=1, carried=0)
assert read("delta-comparison")["counts"] == dict(added=1, modified=1, removed=0, unchanged=0, carried=2)
first, second, third = (read(name) for name in ("first", "second", "third"))
assert [s["version"] for s in (first, second, third)] == [1, 2, 3]
assert [s["row_count"] for s in (first, second, third)] == [3, 4, 3]
assert second["parent_snapshot_id"] == first["snapshot_id"]
assert third["parent_snapshot_id"] == second["snapshot_id"]
assert read("full-rejection")["decision"] == "rejected"
assert read("full-rejection")["snapshot_id"] is None
assert read("after-rejection")["snapshot_id"] == second["snapshot_id"]
assert read("head")["snapshot_id"] == third["snapshot_id"]
assert [s["version"] for s in read("history")["snapshots"]] == [3, 2, 1]
assert not read("final-queue")["pending"]
base_origin = read("base-ingestion")["submission_id"]
delta_origin = read("delta-ingestion")["submission_id"]
origins = {r["data"]["sku"]: r["source_submission_id"] for r in second["records"]}
assert origins == {"000101": delta_origin, "000102": base_origin, "000103": base_origin, "000104": delta_origin}
assert all(r["source_submission_id"] == read("refreshed-ingestion")["submission_id"] for r in third["records"])
print("Accepted version 1: 3 records")
print("Accepted version 2: 4 records (delta; original row lineage preserved)")
print("Stale full comparison rejected: head unchanged")
print("Accepted version 3: 3 records (refreshed full feed)")
print("Preview approval blocked; decision replay and history verified.")
print(f"PASS — reports: {p}")
PY
