# Security scope

This is an early local-development platform with local administrative CSV/XLSX ingestion and deterministic business validation and historical proposals. No authentication or authorization is implemented and no public customer-data routes exist. Do not make a remote deployment accessible to untrusted users or add real customer data until access controls, retention, upload limits, backup/restore, secret management and security review are in place.

Report vulnerabilities privately to the repository owner after the repository is established; do not put credentials or customer data in public issues. There is not yet a hosted disclosure address.

Database URLs and passwords are supplied via environment settings; parameter values are hidden in SQLAlchemy logging. The ingestion CLI validates mappings, caps source and expanded input sizes, uses protected XML parsing, and never evaluates Excel formulas. The storage root and input paths are trusted local administrator paths. Contract JSON accepts only bounded declarative rules; there is no executable expression, regex or arbitrary script interface. Contract versions are immutable under normal SQL writes. Validation reports omit source values, retain bounded diagnostics and keep full severity totals. Database-owner actions are not constrained by a tamper-proof mechanism. Stored bytes and JSONB values may contain sensitive information; keep the volume and database private. Reports omit row values unless explicitly requested. File retention, secure deletion, export escaping, rate limiting and untrusted-upload threat modeling are deferred. Health responses expose only status and application version. The Compose stack binds published ports to 127.0.0.1. The local Docker setup shares its development database role between migrations and runtime. Before hosted deployment, split migration and runtime privileges and use a non-superuser runtime role. This is not a production security assessment.

Phase 4 comparison reports default to metadata only; optional detailed values are for trusted local review. Record-key hashes are not anonymization. Comparisons are proposals, never approval or automatic deletion. Stored evidence has SQL mutation guards but a database owner remains trusted.

Phase 5 introduces local operator-attributed decisions, not authenticated
identities. Approval requires the current accepted baseline, current contract,
matching latest validation, recomputed evidence and explicit acknowledgement of
warnings. Snapshot values remain private, retrieved only with an explicit CLI
flag. The application never automatically rewinds or deletes the accepted head.
Database owners and trusted local callers can bypass application controls;
authentication, access policy, backup/reconciliation and a security review remain
deployment prerequisites. Review notes must not contain secrets or private data.
