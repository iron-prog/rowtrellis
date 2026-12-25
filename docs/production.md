# Production deployment and operational runbook

![Production deployment topology](images/architecture/deployment.svg)

The diagram shows the intended single-host Compose topology; public ingress and trusted TLS require explicit operator configuration.

Phase 9 introduced a separate, single-host deployment candidate. Phase 10 (0.10.0)
adds customer invitations in the additive migration `20261224_0008`. Existing
datasets and accounts are unchanged.
The existing development deployment and all business workflows remain supported.
This is not a managed SaaS, high-availability cluster or security certification.

## Architecture and trust boundaries

- Browser → HTTPS nginx → FastAPI → private PostgreSQL and original-file volume.
  The browser receives no admin, DB or monitoring credential. The API and database
  have no published host ports. TLS terminates at the edge; traffic on the
  private Docker networks is not independently TLS-encrypted.
- API, worker, scheduler and migration use constrained containers, separate
  process lifecycles and bounded resources. The production API uses one worker
  process so in-process rate budgets and HTTP metrics are coherent.
- Separate PostgreSQL roles: bootstrap superuser, migration/restore owner, and
  application runtime. Runtime can perform application DML but cannot create
  schema objects, assume the owner role or change the migration marker. Workspace
  isolation remains at the application level; there is no PostgreSQL RLS.
- Prometheus scrapes API metrics using a separate mounted bearer credential.
  The host monitoring socket binds to loopback. Metrics have no customer names,
  records, workspace IDs, source filenames, raw URLs or credential values.
- The trusted host is responsible for Docker administration, private credentials,
  certificates, disk encryption, updates and retention. Docker administrators
  can access the database and files regardless of application permissions.

## Start a local production-shaped instance

Use Docker Engine/Desktop with Compose v2, Python 3.11 or later, curl and
OpenSSL 3 (on macOS use the Homebrew openssl@3 executable on PATH if needed).
Allow approximately 6–8 GB and sufficient disk space for a small synthetic
deployment; these are planning values, not capacity test results. The default
ports 8443 and 9090 are independent of the development stack.

From the repository root, on first setup only:

```sh
cp .env.production.example .env.production
python3 scripts/production.py init-secrets --host localhost --self-signed
python3 scripts/production.py preflight --host localhost
docker compose --env-file .env.production -f compose.production.yaml up -d --build
docker compose --env-file .env.production -f compose.production.yaml ps -a
curl --fail --cacert production-secrets/tls-cert.pem https://localhost:8443/api/health/processing
```

The self-signed certificate is for local testing only and expires in 30 days.
Do not bypass browser certificate warnings. Use a trusted local certificate
authority if browser testing is needed. Preflight checks distinct, correctly
formatted secret files, restrictive directory permissions, key/certificate match,
certificate name and remaining lifetime, and resolved Compose configuration.
It does not establish public trust in the certificate chain.

The first start creates an independent database and files volume. Do not import
development volumes. The migration container must succeed before runtime starts.
For a new customer, use an invitation rather than sharing a password:

```sh
docker compose --env-file .env.production -f compose.production.yaml exec -T api dataguard invite-customer \
  --workspace-slug pilot --workspace-name "Pilot Customer" \
  --username pilot-admin --display-name "Pilot Administrator"
```

Send the returned private activation code securely to the intended recipient.
They activate via the dashboard and set their own password. Codes are single-use.
Do not print or save codes in CI logs, public tickets or analytics. Legacy
`create-user` and `bootstrap-workspace` remain available to trusted operators
for existing installations. See [customer onboarding](customer-onboarding.md).
Production Swagger, Redoc and OpenAPI are disabled.

## Prepare a real host

1. Use a dedicated patched host, a firewall and regular OS/container updates.
   Keep SSH restricted, do not publish the database, and reserve the monitoring
   port for loopback/SSH tunnel access. Set DNS before making any public changes.
2. Set an exact `DATAGUARD_PUBLIC_HOST` in the production env file. Generate
   secrets without `--self-signed`, into an empty private directory:
   `python3 scripts/production.py init-secrets --host YOUR_DNS_NAME`.
   Install the CA-issued certificate full chain as `tls-cert.pem` and matching
   key as `tls-key.pem`. They must match the host and remain valid for at least
   seven days. Set all mounted files to 0444 inside the 0700 secret directory.
   Compose bind-mounted secrets preserve host mode; directory traversal is
   restricted to the host owner. Do not upload/commit secret files; host root
   and Docker admins are trusted. Restrict backups of the directory too.
3. Preflight with the exact host. Only when the other release gates are passed,
   explicitly choose the HTTPS bind address and port, and open only that
   firewall port. Configure DNS, certificate renewal and clock synchronization.
   Verify HTTPS from an external client using normal CA validation.
4. Run the isolated smoke below, inspect alerts, test recovery, and provision
   real accounts only after review. Keep private data out of synthetic demos.
5. On certificate/metrics token renewal, replace files safely, run preflight
   and recreate affected services (bind mounts may retain old inodes).
   DB password rotation is a planned maintenance operation: update the actual
   PostgreSQL role password together with the mounted file and recreate
   consumers. Changing files alone does not update a previously initialized DB.

Default resource caps are intentional starting points. Monitor processing age,
memory and disk before tuning them. An exhausted DB or files volume can halt
processing. There is no multi-host consensus/failover or automated autoscaling.

## Monitor and diagnose

Open `http://127.0.0.1:9090/targets` and `/alerts` on the host; use an SSH
tunnel remotely rather than exposing this endpoint. Scrape target `dataguard`
should be UP. Eight alert rules cover scrape, database/schema, missing
worker/scheduler, delayed due jobs, recent failed jobs, storage availability
and capacity, and elevated API 5xx ratio.

Useful PromQL queries:

| Signal | Query |
| --- | --- |
| DB schema readiness | `dataguard_database_ready` |
| Job backlog | `dataguard_jobs{status="queued"}` |
| Oldest due job (seconds) | `dataguard_oldest_due_job_seconds` |
| Worker/scheduler heartbeats | `dataguard_processing_nodes` |
| API requests per second | `sum(rate(dataguard_http_requests_total[5m]))` |
| Approximate API p95 seconds | `histogram_quantile(0.95,sum by(le)(rate(dataguard_http_request_duration_seconds_bucket[5m])))` |
| Storage free ratio | `dataguard_storage_available_bytes / dataguard_storage_capacity_bytes` |

Prometheus retention is capped at 15 days and 1 GB of retained blocks, not a
hard maximum volume size. HTTP counters reset on API restart; operational
gauges reflect the database. No external alert receiver is configured; rules
evaluate locally but do not page anyone. Configure and test Alertmanager or
your organization's delivery system before onboarding paying customers.

```sh
docker compose --env-file .env.production -f compose.production.yaml logs --tail=100 api worker scheduler migrate
```

The nginx access log omits the URI/query and API request logs use generated
request ID, route template, status and duration. Service logs rotate. Keep all
logs restricted, including infrastructure error logs that may contain request
metadata. Never put secrets in URLs or attach raw production logs to issues.
During maintenance, scrape and heartbeat alerts are expected. After a failed
job, use its authorized dashboard metadata to investigate, not raw logs or
manual database updates. A failed migration must be investigated before restart.

## Consistent maintenance backup

Create a restricted directory and stop all writers (including trusted local
administrative CLI processes) before backing up. This is intentionally a
downtime backup, not an online point-in-time backup. The operator rejects running
application services and open owner/runtime connections; the operator is also
responsible for excluding superuser/manual writers for the entire maintenance
window.

```sh
mkdir -p backups && chmod 700 backups
docker compose --env-file .env.production -f compose.production.yaml stop web api worker scheduler
python3 scripts/production.py backup "backups/$(date -u +%Y%m%dT%H%M%SZ)" --confirm-maintenance
```

Use the resulting directory in `python3 scripts/production.py verify backups/BUNDLE_NAME`.
Each bundle contains a custom-format PostgreSQL dump, a regular-file tar of
only DB-referenced original bytes (each verified against size and SHA-256) and
a manifest with schema and file hashes. Unreferenced originals are omitted;
the live store is not pruned. An incomplete bundle is not published. Backups
are private plaintext, not encrypted or authenticated by these hashes. Encrypt
and authenticate offsite copies, enforce retention, and never restore an
untrusted PostgreSQL dump. File hashes detect accidental damage, not a malicious
party who can modify both data and manifest. Protect credentials separately.

Resume the original installation after the backup succeeds:

```sh
docker compose --env-file .env.production -f compose.production.yaml up -d
```

If backup fails, investigate and explicitly decide when to resume; the operator
does not restart writers. Keep periodic tested copies off the deployment host.
The recovery point is the most recent successful backup; recovery time depends
on data size and infrastructure, and has no guaranteed SLA.

## Restore to a fresh isolated project

Never restore over the original project. Create a fresh `.env.restore` using
the example, set `DATAGUARD_SECRET_DIR=./restore-secrets`, use different
HTTPS/Prometheus ports (e.g. 9443/19091), and a matching host. Keep this directory
inside an ignored private secrets directory or outside the repository.
For a localhost-only recovery drill:

```sh
python3 scripts/production.py init-secrets --secrets-dir ./restore-secrets --host localhost --self-signed
python3 scripts/production.py --env-file .env.restore --project dataguard-restored preflight --secrets-dir ./restore-secrets --host localhost
docker compose --env-file .env.restore -f compose.production.yaml -p dataguard-restored build
docker compose --env-file .env.restore -f compose.production.yaml -p dataguard-restored up -d --wait db
python3 scripts/production.py --env-file .env.restore --project dataguard-restored restore backups/BUNDLE_NAME --confirm-fresh-target
docker compose --env-file .env.restore -f compose.production.yaml -p dataguard-restored up -d
```

Restore verifies the schema and archive before admitting traffic, requires an
empty application schema and storage, restores data as the migration owner,
revalidates referenced originals and reapplies migration marker protection.
It invalidates all browser sessions and outstanding invitation codes and clears process heartbeats, preserving
durable non-approval work; expired claims follow normal lease recovery. All queued
and running approval intents are cancelled with recovery_review_required and an
audit event. Review recovered memberships, account/password state and comparison
evidence before reopening ingress. A reviewer must submit a fresh explicit
approval after recovery. The target may be partially restored if an operation
fails: do not start it. Investigate and use a new isolated fresh target if
necessary. The source is not modified by recovery. Confirm actual user login,
dataset head and original download, review/audit history and job processing
before switching traffic. Backups do not contain new host credentials,
TLS certs or monitoring history. Backups are revision-specific: restore a Phase 9
bundle using the Phase 9 code and isolated recovery volumes, then upgrade that
recovered installation to Phase 10. Do not manually edit the backup manifest or
revision marker to bypass the schema check.

## Release verification

```sh
./scripts/smoke-production.sh
```

The script creates two randomly named disposable Compose projects, generated
secrets and local TLS certificates, checks HTTPS and security headers, blocked
metrics/docs, actual Prometheus scrape, restricted DB role, durable job flow
with worker restart, then stops writers, exports, restores into a new database
with different credentials, compares business row fingerprints and runs the
synthetic workflow again. It also verifies an outstanding invitation restored
from the backup cannot be redeemed. It removes only those QA projects and their volumes.
Default QA ports 18443 and 19090 must be free; override with
`DATAGUARD_QA_HTTPS_PORT` and `DATAGUARD_QA_PROMETHEUS_PORT` if necessary.
The existing development stack is unaffected.

CI runs the same production smoke and checks locked runtime dependencies
against advisories. Complete this on your actual target Docker runtime. Before
accepting sensitive customer data, also verify the certificate chain and
firewall, configure alert delivery, review current dependency findings and
container images (including digest pinning and image scanning), specify data
retention/deletion and encrypted offsite backup policies, test restore from
offsite, conduct independent security and realistic load testing, and address
MFA/SSO and any customer/regulatory requirements. No independent penetration,
scale or availability guarantee is asserted.

## Workspace usage and original-file reconciliation (0.10.1)

Configure the same `DATAGUARD_WORKSPACE_MAX_*` values for API, worker and scheduler
via the production environment file. These are logical limits, not disk quotas.
Use the overview and scoped usage endpoint to monitor headroom. Set host volume
and backup alerts independently. Heavy writes in the production HTTP API must
use durable jobs. Local CLI is trusted operator access; do not expose it.

After a verified maintenance backup, stop all writers including any manually
started runtime containers and CLI sessions. Check unreferenced content-addressed
files before choosing whether to remove them:

```sh
python3 scripts/production.py check-orphans --confirm-maintenance
python3 scripts/production.py prune-orphans --confirm-maintenance --confirm-delete-unreferenced
```

The first command is read-only; the second deletes only verified unreferenced
canonical originals. Shared references across all workspaces are preserved.
Unexpected or corrupt files stop the operation; unknown temporary filenames
are not deleted automatically. Never run either while writes can occur.
