# Contributing

Start with the scope in the README and architecture notes. Open or discuss an issue before widening the scope. Keep changes small, explain data invariants, and use synthetic or anonymized fixtures only.

Run the backend and frontend checks in the README. Schema changes require a new explicit Alembic revision and real PostgreSQL migration/constraint tests. Do not edit a migration that has already shipped. Never rely on ORM create_all in application startup.

Use a descriptive commit message, preferably signed off with `git commit -s` to certify the contribution. Do not commit keys, .env, actual customer spreadsheets, database dumps or generated dependencies. Review external code and licenses before introducing them.
