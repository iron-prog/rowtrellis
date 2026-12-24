# Security scope

DataGuard Phase 8 is a local-development platform with authenticated REST
operations. Do not expose this stack to the public internet or use real customer
data yet. Report vulnerabilities privately to the repository owner; never include
credentials or customer data in public issues.

- Passwords are salted PBKDF2-HMAC-SHA256 hashes (600,000 rounds). Session tokens
  are random 256-bit opaque bearer credentials; only SHA-256 digests are stored.
  Accounts are operator-provisioned; no public registration, reset by email, or
  default credentials. Sessions expire and are revocable. Password changes and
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
  DB URLs/passwords come from environment settings and query parameters are
  hidden in SQLAlchemy logging. Never log bearer tokens, credentials or source
  values in clients.
- Compose binds ports to loopback and shares a development DB role between
  migration/runtime. Before production, add TLS, least-privilege DB roles,
  network restrictions, secrets management, MFA or external SSO, distributed
  throttling/quotas, dedicated worker resource isolation, retention/reconciliation,
  backup/restore, monitoring and independent security review. This is not a
  production security assessment.

- Queued jobs hold bounded upload bytes and immutable intent in PostgreSQL; authorization is checked again at execution, and raw payloads and leases are never exposed in job metadata. Terminal writes clear queued bytes logically, not from backups or WAL. Recurring schedules never approve.

See [authorization and deployment limits](docs/auth-api.md) and [processing reliability](docs/processing.md).
