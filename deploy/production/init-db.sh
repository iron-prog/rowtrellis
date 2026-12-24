#!/bin/sh
# Runs only for a fresh PostgreSQL volume. The image runs init as postgres.
set -eu
DATAGUARD_OWNER_PASSWORD=$(cat /run/secrets/db_owner_password)
DATAGUARD_APP_PASSWORD=$(cat /run/secrets/db_app_password)
for value in "$DATAGUARD_OWNER_PASSWORD" "$DATAGUARD_APP_PASSWORD"; do
    [ "${#value}" -eq 64 ] || { echo "Invalid database secret length" >&2; exit 1; }
    case "$value" in *[!0-9a-f]*) echo "Invalid database secret format" >&2; exit 1;; esac
done
[ "$DATAGUARD_OWNER_PASSWORD" != "$DATAGUARD_APP_PASSWORD" ] || {
    echo "Database role secrets must differ" >&2; exit 1;
}
export DATAGUARD_OWNER_PASSWORD DATAGUARD_APP_PASSWORD
# psql imports secrets via its environment, not argv. Avoid SQL echo or logging.
psql --no-psqlrc -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv owner_password DATAGUARD_OWNER_PASSWORD
\getenv app_password DATAGUARD_APP_PASSWORD
CREATE ROLE dataguard_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'owner_password';
CREATE ROLE dataguard_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_password';
ALTER DATABASE dataguard OWNER TO dataguard_owner;
REVOKE ALL ON DATABASE dataguard FROM PUBLIC;
GRANT CONNECT ON DATABASE dataguard TO dataguard_app;
ALTER SCHEMA public OWNER TO dataguard_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO dataguard_app;
ALTER DEFAULT PRIVILEGES FOR ROLE dataguard_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO dataguard_app;
ALTER DEFAULT PRIVILEGES FOR ROLE dataguard_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO dataguard_app;
SQL
unset DATAGUARD_OWNER_PASSWORD DATAGUARD_APP_PASSWORD
