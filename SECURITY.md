# Security scope

This is an early local-development foundation. No authentication or authorization is implemented and no public customer-data routes exist. Do not make a remote deployment accessible to untrusted users or add real customer data until access controls, retention, upload limits, backup/restore, secret management and security review are in place.

Report vulnerabilities privately to the repository owner after the repository is established; do not put credentials or customer data in public issues. There is not yet a hosted disclosure address.

Database URLs and passwords are supplied via environment settings; parameter values are hidden in SQLAlchemy logging. Health responses expose only status and application version. The Compose stack binds published ports to 127.0.0.1. The local Docker setup shares its development database role between migrations and runtime. Before hosted deployment, split migration and runtime privileges and use a non-superuser runtime role. This is not a production security assessment.
