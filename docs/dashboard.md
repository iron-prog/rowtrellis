# Phase 7 — interactive customer dashboard

The dashboard is a real client of the versioned Phase 6 REST API; no demo
metrics, sample data or mock credentials are embedded in the application.
The existing API and CLI remain usable. No migration or new application
runtime dependency is required.

## Start and sign in

```sh
docker compose up -d --build
curl -f http://127.0.0.1:8080/api/health/ready
```

Open http://127.0.0.1:8080 and sign in with your operator-provisioned account.
See [provisioning](auth-api.md) if you do not have an account and workspace
membership. Select the workspace in the sidebar. The dashboard lists only
your memberships and obtains the current role from the server.

## Customer workflow

1. An administrator creates a supplier and its dataset, opens **Contracts**,
   imports or edits the contract JSON, reviews it and publishes the immutable
   version. Example: `examples/inventory-contract.json`.
2. A contributor opens the dataset's **Submissions** tab and chooses
   **Upload file**. Select full replacement or delta update. Inspect the CSV
   or XLSX first; select a worksheet for multi-sheet workbooks. Review
   canonical field names, types and nullable flags, or import a mapping
   using `examples/inventory-mapping.json`.
3. Upload and stage the file. Inspect normalization errors and exact source-row
   counts. Choose a contract version and run business validation. Read
   severity counts, retained findings, and any omitted-detail count.
4. Run historical comparison against the current accepted head (or an explicit
   snapshot/preview). Review added, modified, removed, unchanged and carried
   records and projected validation. Enable before/after values only when
   needed. Preview baselines cannot be approved.
5. A reviewer opens the dataset review queue or submission report. Approve
   eligible evidence or reject with a reason. Warnings require a note and
   acknowledgement. The backend checks the current head and latest contract
   before publication; stale comparisons cannot advance the head.
6. Inspect snapshot history, current accepted head, record provenance, and
   decision history. Original file download goes through the authenticated API.
7. Admins manage existing account memberships by UUID; admins and reviewers
   can read audit events. The account screen provides password change and
   session revocation. Global identity provisioning remains a trusted CLI
   operation.

The overview uses exact aggregate counts with recent submissions. Directory,
submission, contract, review, snapshot, member and audit lists are paginated;
report details are bounded by the backend. The API is the authorization
authority and the UI hides mutation controls for unauthorized roles.

## Implementation and limitations

- React/TypeScript with same-origin `/api/v1` requests and a responsive
  layout. Viewers can navigate reports and download original files but
  cannot mutate business state. Credentials are kept in memory only; a
  page reload requires sign-in. The UI aborts stale queries and unmounts
  workspace-specific state on workspace changes. An already-dispatched
  server mutation may still complete; refresh before retrying it.
- `GET /v1/workspaces/W/overview`: read permission, scoped server-side
  aggregates and ten latest submission metadata records. No raw row values.
- `POST /v1/workspaces/W/datasets/D/preview`: writer permission; bounded
  filename and base64 file input with optional worksheet. It returns
  worksheet names or parsed headers, row and blank-row counts. It never
  persists source files, normalized rows, or submissions. Actual staging
  re-parses and validates the file; preview is not a security boundary.
- File inspection remains synchronous; upload, validation, comparison and
  explicit approval now enqueue durable jobs in Phase 8. Preview and staging
  each transmit the bounded file. No streaming/resumable upload, visual
  business-rule editor or bulk dataset actions. See [job operations](processing.md).
  Contracts use a JSON editor; account and workspace creation use the CLI.
- Large integer values in responses are displayed as digit strings instead
  of lossy JS numbers. Decimal fields are already exact strings. Modern
  browsers are required; nginx restricts static-page script and network
  sources to same-origin.
- Not production-ready: see [security scope](../SECURITY.md).

## Browser regression test

Run against a disposable local instance only. The script creates uniquely named
synthetic accounts, two workspaces, and data/history; it intentionally does not
delete the evidence.

```sh
python3 -m venv .dashboard-qa
.dashboard-qa/bin/python -m pip install playwright==1.62.0
.dashboard-qa/bin/python -m playwright install chromium
.dashboard-qa/bin/python scripts/demo-dashboard.py
```

Use `--screenshots /tmp/dataguard-ui` for optional synthetic-data screenshots.
For a native backend and Vite instance, use `--native`. The CI Compose smoke
job runs this test through the same nginx origin as the Docker deployment.
