#!/usr/bin/env bash
# Disposable TLS production-stack and restore drill. Never use real volumes.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
root=$(pwd)
qa=$(mktemp -d "${TMPDIR:-/tmp}/dataguard-prod-qa.XXXXXX")
suffix=$(python3 -c 'import secrets; print(secrets.token_hex(5))')
primary="dataguard-prod-qa-$suffix"
restore="dataguard-restore-qa-$suffix"
envfile="$qa/production.env"
https_port=${DATAGUARD_QA_HTTPS_PORT:-18443}
prom_port=${DATAGUARD_QA_PROMETHEUS_PORT:-19090}
secret_dir="$qa/secrets"
cat > "$envfile" <<EOF
DATAGUARD_PUBLIC_HOST=localhost
DATAGUARD_HTTPS_BIND=127.0.0.1
DATAGUARD_HTTPS_PORT=$https_port
DATAGUARD_PROMETHEUS_PORT=$prom_port
DATAGUARD_SECRET_DIR=$secret_dir
EOF
export DATAGUARD_PUBLIC_HOST=localhost DATAGUARD_HTTPS_BIND=127.0.0.1
export DATAGUARD_HTTPS_PORT="$https_port" DATAGUARD_PROMETHEUS_PORT="$prom_port"
export DATAGUARD_SECRET_DIR="$secret_dir"
compose() { docker compose --env-file "$envfile" -f "$root/compose.production.yaml" -p "$@"; }
cleanup() {
    rc=$?
    if (( rc != 0 )); then
        compose "$primary" logs --tail=80 >&2 || true
        compose "$restore" logs --tail=80 >&2 || true
    fi
    compose "$primary" down -v --remove-orphans >/dev/null 2>&1 || true
    compose "$restore" down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$qa"
    exit "$rc"
}
trap cleanup EXIT
python3 scripts/production.py init-secrets --secrets-dir "$secret_dir" --self-signed
python3 scripts/production.py --env-file "$envfile" --project "$primary" preflight --secrets-dir "$secret_dir" --host localhost
compose "$primary" up -d --build
base="https://localhost:$https_port"
tls() { curl --cacert "$secret_dir/tls-cert.pem" --silent --show-error --max-time 10 "$@"; }
ready() {
    for i in $(seq 1 60); do
        if tls --fail "$base/api/health/processing" > "$qa/ready.json"; then
            python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["version"] == "0.10.1"' "$qa/ready.json"
            return 0
        fi
        sleep 2
    done
    return 1
}
ready
tls --fail -D "$qa/headers" "$base/" -o "$qa/index.html"
grep -iq '^Strict-Transport-Security:' "$qa/headers"
grep -iq '^Content-Security-Policy:' "$qa/headers"
grep -iq '^X-Frame-Options: DENY' "$qa/headers"
for endpoint in metrics docs redoc openapi.json; do
    test "$(tls -o /dev/null -w '%{http_code}' "$base/api/$endpoint")" = 404
done
# The API and DB must have no published port binding.
compose "$primary" ps --format json api db > "$qa/ports.json"
python3 - "$qa/ports.json" <<'PYTHON'
import json,sys
raw=open(sys.argv[1]).read().strip()
if raw.startswith("["):
    records=json.loads(raw)
else:
    records=[json.loads(line) for line in raw.splitlines() if line.strip()]
assert records and not any(p.get("PublishedPort") for r in records for p in (r.get("Publishers") or []))
PYTHON
compose "$primary" exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
compose "$primary" exec -T prometheus promtool check rules /etc/prometheus/rules.yml
for i in $(seq 1 30); do
    if curl --fail --silent --max-time 4 "http://127.0.0.1:$prom_port/api/v1/query?query=up%7Bjob%3D%22dataguard%22%7D" > "$qa/prom.json" && python3 -c 'import json,sys; r=json.load(open(sys.argv[1]))["data"]["result"]; assert r and all(x["value"][1]=="1" for x in r)' "$qa/prom.json"; then break; fi
    sleep 2
done
python3 -c 'import json,sys; r=json.load(open(sys.argv[1]))["data"]["result"]; assert r and all(x["value"][1]=="1" for x in r)' "$qa/prom.json"
python3 scripts/demo-jobs.py --production --env-file "$envfile" --project "$primary" --base-url "$base/api/v1" --ca-file "$secret_dir/tls-cert.pem" --restart-worker
compose "$primary" exec -T api python - <<'PY'
from dataguard.config import Settings
from dataguard.db import build_engine
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
engine = build_engine(Settings())
for statement in ("CREATE TABLE forbidden_prod_qa (id int)",
                  "UPDATE alembic_version SET version_num=version_num",
                  "SET ROLE dataguard_owner"):
    try:
        with engine.begin() as conn:
            conn.execute(text(statement))
    except DBAPIError as error:
        assert getattr(error.orig, "sqlstate", "") == "42501"
    else:
        raise AssertionError("Runtime role has unexpected privilege")
print("restricted runtime database role verified")
PY
# Keep an unused enrollment in the backup; restoration must revoke it.
compose "$primary" exec -T api dataguard invite-customer --workspace-slug recovery-invite \
    --workspace-name "Recovery QA" --username recovery-qa --display-name "Recovery QA" \
    > "$qa/pending-invite.json"
compose "$primary" stop web api worker scheduler prometheus
fingerprint() {
    for table in snapshots snapshot_records approvals dataset_heads processing_jobs submissions; do
        compose "$1" exec -T db psql -X -U postgres -d dataguard -tAc "SELECT '$table',count(*),md5(coalesce(string_agg(row_to_json(s)::text, ',' ORDER BY row_to_json(s)::text),'')) FROM $table s"
    done
}
fingerprint "$primary" > "$qa/before.txt"
python3 scripts/production.py --env-file "$envfile" --project "$primary" backup "$qa/backup" --confirm-maintenance
python3 scripts/production.py verify "$qa/backup"
# Fresh credentials and certificate; the backup contains data, not server secrets.
secret_dir="$qa/restore-secrets"
export DATAGUARD_SECRET_DIR="$secret_dir"
python3 scripts/production.py init-secrets --secrets-dir "$secret_dir" --self-signed
python3 scripts/production.py --env-file "$envfile" --project "$restore" preflight --secrets-dir "$secret_dir" --host localhost
compose "$restore" up -d --wait db
python3 scripts/production.py --env-file "$envfile" --project "$restore" restore "$qa/backup" --confirm-fresh-target
fingerprint "$restore" > "$qa/after.txt"
cmp "$qa/before.txt" "$qa/after.txt"
compose "$restore" up -d --no-build
ready
python3 - "$base" "$qa/pending-invite.json" "$secret_dir/tls-cert.pem" <<'PYTHON'
import json, ssl, sys, urllib.request, urllib.error
base, filename, ca = sys.argv[1:]
code = json.load(open(filename))["activation_code"]
request = urllib.request.Request(base + "/api/v1/auth/activate",
    data=json.dumps({"activation_code": code, "password": "Synthetic restore QA password"}).encode(),
    headers={"Content-Type": "application/json"}, method="POST")
try:
    urllib.request.urlopen(request, context=ssl.create_default_context(cafile=ca), timeout=10)
except urllib.error.HTTPError as exc:
    assert exc.code == 409 and json.load(exc)["error"] == "invitation_unavailable"
else:
    raise AssertionError("Restored invitation must be revoked")
print("Restored outstanding invitation invalidated")
PYTHON
python3 scripts/demo-jobs.py --production --env-file "$envfile" --project "$restore" --base-url "$base/api/v1" --ca-file "$secret_dir/tls-cert.pem"
printf 'Production TLS, monitoring, restricted roles and backup/restore drill passed.\n'
