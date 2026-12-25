# Security scope

RowTrellis Phase 10 has a separate single-host production deployment candidate.
Do not expose the development stack publicly; complete the production release
gates before using sensitive customer data. Report vulnerabilities privately to the repository owner; never include
credentials or customer data in public issues.

- Passwords are salted PBKDF2-HMAC-SHA256 hashes (600,000 rounds). Session tokens
  are random 256-bit opaque bearer credentials; only SHA-256 digests are stored.
  Accounts are created by a trusted operator or through a scoped
  administrator-issued invitation; no unrestricted registration, reset by email,
  or default credentials. Invitation codes are 256-bit opaque secrets, stored
  only by digest, time-limited (1–168 hours), single-use and revocable. Users
  choose their own password. Enrollment cannot attach an existing username or
  cross workspace boundaries; existing accounts use membership grants. The
  initial operator invitation is valid only while the new workspace has no
  members. Issuing admins losing their role or being disabled invalidate their
  outstanding codes. Activation is rate limited alongside login. Share codes
  privately; no email/SSO identity proof or delivery service is built in.
  A backup restore revokes all outstanding invitation codes. Sessions expire and are revocable. Password changes and
  account disable revoke sessions. Login has a persistent per-account failure
  window plus a bounded per-process budget; distributed rate limits and MFA are
  not implemented.
- Every REST business operation checks session, workspace membership, action
  permission and all supplied resource IDs. Missing or foreign IDs produce
  the same 404. Reads/changes are serialized with membership and session
  revocation. Admins can also approve; enforced separation of duties is deferred.
  The application derives review and audit actor identity from the session.
- JSON request bodies and upload parsing are bounded; original filenames are
  not server paths. XML is protected, formulas are never evaluated, contracts
  contain bounded declarative rules, and downloads verify size and SHA-256.
  Private responses use no-store; validation errors do not echo supplied inputs.
  Reports omit row values unless requested by an authorized member. Record-key
  hashes are not anonymization.
- The dashboard keeps bearer tokens only in React memory; reloading signs out locally. Requests use a same-origin proxy and private responses are not cached. Workspace switches tear down previous views and cancel stale client requests. The API is the permission authority; hiding controls is not authorization.
- The database enforces same-dataset relationships, contract immutability,
  review rules, snapshot consistency and forward-only heads. Database owners,
  local CLI callers and storage administrators are trusted: no RLS or
  tamper-proof external audit. Stored bytes and JSONB can contain sensitive data.
  Development DB credentials come from local environment settings; production
  mandates mounted secret files. SQLAlchemy hides query parameters. Never log bearer tokens, credentials or source
  values in clients.
- Development Compose shares a DB role for migration/runtime. Separate production
  Compose terminates TLS at a restricted nginx proxy, isolates DB networking,
  separates migration ownership and runtime DML, disables interactive API docs,
  mounts distinct credentials, limits container resources and rate-limits requests.
  Operational metrics require a dedicated bearer secret and are not routed through
  the public proxy. Backups include database and verified referenced originals;
  host-protected backup bytes are not encrypted or signed by RowTrellis.
- Remaining release gates: trusted TLS certificate and firewall, encrypted offsite
  backups and recovery testing, configured alert delivery, independent dependency,
  container image and penetration review, load/capacity testing, retention policy,
  MFA/SSO as required and distributed quotas for a multi-host deployment. This is
  not a security certification. The database runtime role has broad application
  DML; application authorization is the workspace isolation boundary.

- Queued jobs hold bounded upload bytes and immutable intent in PostgreSQL; authorization is checked again at execution, and raw payloads and leases are never exposed in job metadata. Terminal writes clear queued bytes logically, not from backups or WAL. Recurring schedules never approve.

See [production runbook](docs/production.md), [authorization and deployment limits](docs/auth-api.md) and [processing reliability](docs/processing.md).

See [customer onboarding](docs/customer-onboarding.md) for private enrollment and pilot handoff.

### Release 0.10.1 boundaries

Customer writes use strict UTF-8 JSON checks. Logical workspace caps and a
durable queue limit growth but are not a physical storage quota or a complete
DoS defense. Configure external connection and disk limits. The single-host
pilot is not an independently audited multi-tenant SaaS deployment. Recovery
cancels unfinished approval jobs; reconcile restored access before reopening
ingress. Snapshot export is tenant-scoped, audit logged and integrity checked.
Use JSON for exact interchange; CSV changes text representation for spreadsheet
safety and does not guarantee identical behavior in every spreadsheet program.
