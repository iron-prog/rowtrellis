# Phase 6 — authenticated REST API

RowTrellis exposes a versioned JSON REST interface over the existing synchronous
business engines. The direct development URL is `http://127.0.0.1:8000/v1`;
nginx proxies `http://127.0.0.1:8080/api/v1`. Both are loopback only. Open
`http://127.0.0.1:8000/docs` for the OpenAPI schema and Swagger UI.

## Provisioning and session lifecycle

The trusted local operator provisions global identities:

```sh
docker compose exec -it api dataguard create-user --username alice --display-name Alice
docker compose exec -T api dataguard bootstrap-workspace \
  --workspace-slug demo --workspace-name Demo --admin-user-id ALICE_UUID
docker compose exec -it api dataguard create-user --username bob --display-name Bob
docker compose exec -T api dataguard set-member \
  --workspace-id WORKSPACE_UUID --user-id BOB_UUID --role reviewer
```

Passwords are read interactively or with an explicit `--password-stdin` option;
never supply passwords on argv. Usernames have 3–64 ASCII characters and are
case-insensitive. Passwords have 15–128 characters. The operator may reset
passwords using `reset-password --user-id UUID` and activate/deactivate users
with `enable-user` / `disable-user`. Disable and reset revoke all sessions.
A workspace bootstrap may grant an existing workspace's membership, but does
not silently rename it. No existing Phase 1–5 workspace becomes accessible
without a deliberate membership grant. Operator commands bypass REST access
checks by design.

Login with `POST /v1/auth/login` and JSON `{"username":"alice","password":"..."}`.
Use the returned `access_token` as `Authorization: Bearer TOKEN`. Never place
tokens in URLs, log them, or commit them. The token is random, stored only via
its SHA-256 digest, valid for eight hours by default
(`DATAGUARD_SESSION_TTL_MINUTES`, 5–1440). Maximum ten simultaneous sessions per
account. Logout invalidates the current session; logout-all and password change
invalidate all account sessions. Unknown, disabled and invalid credentials
return identical authentication errors. Five failures in a 15-minute account
window lock password authentication until the window expires. The process also
limits authentication attempts per minute (default 60, configurable 10–600)
and concurrent password derivations (four). A local operator can reset an
account to regain access. This is not distributed/IP-specific throttling.

## Permission matrix

| Operation | Admin | Contributor | Reviewer | Viewer |
|---|---:|---:|---:|---:|
| Read workspace datasets, original files, reports, review queue, snapshots | Yes | Yes | Yes | Yes |
| Submit, validate, compare | Yes | Yes | No | No |
| Approve or reject | Yes | No | Yes | No |
| Create suppliers/datasets, publish contracts | Yes | No | No | No |
| Read audit events | Yes | No | Yes | No |
| List/manage workspace members | Yes | No | No | No |

Roles are workspace-specific, re-evaluated for each request, not embedded in
tokens. A workspace admin may grant an existing active account by ID; there is
no global account directory available to REST clients. A workspace cannot lose
its last active admin through a role modification. The trusted operator can
disable accounts globally and recover membership if needed. Admins may both
submit and approve: strict maker/checker identity separation is not enforced.

## Endpoints

Paths below are relative to `/v1`; `W` is a workspace UUID. All are authenticated
except login and the health endpoints outside `/v1`.

| Method | Path | Payload / operation |
|---|---|---|
| POST | /auth/login | username, password |
| GET | /auth/me | Current account |
| POST | /auth/logout | Revoke current session |
| POST | /auth/logout-all | Revoke all sessions |
| POST | /auth/password | old_password, new_password |
| GET | /workspaces | My memberships |
| GET | /workspaces/W | Workspace details and current role |
| GET | /workspaces/W/overview | Exact workspace totals and ten recent submissions |
| POST | /workspaces/W/datasets/D/preview | Writer-only bounded file inspection (filename, file_base64, optional sheet); no staging |
| GET | /workspaces/W/members | Membership list |
| PUT / DELETE | /workspaces/W/members/ACCOUNT | Grant role / remove |
| GET / POST | /workspaces/W/suppliers | List / create with name |
| GET | /workspaces/W/suppliers/SUPPLIER | Supplier details |
| GET / POST | /workspaces/W/datasets | List (optional supplier_id) / create with supplier_id, name, slug |
| GET | /workspaces/W/datasets/DATASET | Dataset details |
| GET / POST | /workspaces/W/datasets/DATASET/contracts | Versions / publish declarative contract |
| GET | /workspaces/W/contracts/CONTRACT | Contract rules |
| GET / POST | /workspaces/W/datasets/DATASET/submissions | List / upload |
| GET | /workspaces/W/submissions/SUBMISSION | Metadata |
| GET | /workspaces/W/submissions/SUBMISSION/report | Normalization report |
| GET | /workspaces/W/submissions/SUBMISSION/original | Checksum-verified attachment |
| GET / POST | /workspaces/W/submissions/SUBMISSION/validations | Runs / validate with contract_id |
| GET | /workspaces/W/validations/RUN | Validation report |
| GET / POST | /workspaces/W/validations/RUN/comparisons | Comparisons / optional snapshot_id or reference_id |
| GET | /workspaces/W/comparisons/COMPARISON | Change report |
| POST | /workspaces/W/comparisons/COMPARISON/approve | Optional note, acknowledge_warnings |
| POST | /workspaces/W/comparisons/COMPARISON/reject | Required note |
| POST | /workspaces/W/validations/RUN/reject | Required note |
| GET | /workspaces/W/decisions/DECISION | Decision |
| GET | /workspaces/W/datasets/DATASET/decisions | Decision history |
| GET | /workspaces/W/datasets/DATASET/review-queue | Pending review |
| GET | /workspaces/W/datasets/DATASET/snapshots | Accepted history |
| GET | /workspaces/W/datasets/DATASET/head | Current accepted snapshot |
| GET | /workspaces/W/snapshots/SNAPSHOT | Snapshot report |
| GET | /workspaces/W/audit | Workspace audit events |

Uploads accept JSON containing `filename`, `feed_mode` (full or delta),
`mapping` (an object following the existing mapping spec), and `file_base64`
(standard padded Base64 of original bytes). This deliberate Phase 6 transport
avoids a new multipart dependency. Source bytes are capped at 10 MiB plus
existing parsing/expansion limits. Filenames are not filesystem paths.
Non-upload requests are bounded to 512 KiB (authentication 8 KiB); compressed
requests and non-JSON request bodies are rejected. A request body timeout and
four concurrent body slots limit process memory/concurrency, not a production
DoS defense. Original downloads verify the stored size and digest and use an
attachment header. The storage directory remains trusted and private.

Lists accept `limit` (1–100, default 50) and `offset` (0–100,000) with a
`next_offset` when additional retained entries exist. Report counts continue
to describe the whole submission; findings/changes pages describe retained
evidence only. Snapshots paginate using `after_key` with `limit`.
Reports omit detailed row values unless `include_values=true` is requested.
All workspace members may view raw originals and detailed values; no field
level or supplier-level role model is implied.

Errors use 401 (no valid session, with Bearer challenge), 403 (role denied),
404 (unknown or foreign resource), 409 (state/constraint conflict), 413
(oversized), 415 (unsupported body format), 422 (invalid request), 429 (login
budget), 503 (unavailable or busy). Validation business outcome `block` is a
successful persisted validation report, not an HTTP transport failure.
Approval still enforces Phase 5 rules. A client cannot supply actor identity;
the server uses `user:ACCOUNT_UUID`. Private responses use `Cache-Control: no-store`.

## Verification and boundaries

`python3 scripts/demo-api.py` runs a complete synthetic Docker/HTTP demo.
It creates a fresh workspace and accounts, grants different roles, approves a
full then delta feed using a reviewer, checks denials and revokes sessions.
It leaves synthetic workspace history for inspection; the accounts' random
passwords are not retained. A native backend can use `--native --base-url
http://127.0.0.1:8000/v1` with the same DB and storage environment used by its
CLI. A changed local web port can be supplied with `--base-url`.

Application authorization and resource lookup occur in the same transaction
as the business service; shared account/workspace locks serialize with
revocation and role changes. Foreign UUIDs are checked rather than trusted.
PostgreSQL same-dataset composite constraints add defense in depth but are
not tenant row-level security. A trusted DB/storage operator or local CLI
can bypass application permissions. The REST API is synchronous, not a job
queue. Production TLS, hardened identity management, external audit,
distributed throttles, quotas, retention, backup/restore, operational
monitoring and security review remain future work. Do not expose this
development environment to the public internet.
