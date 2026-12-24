#!/usr/bin/env python3
"""Single-host deployment preflight and consistent maintenance backups.

Never starts a public deployment or stops live services implicitly.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "20261224_0008"
FORMAT = 1
SECRET_NAMES = ("db-admin", "db-owner", "db-app", "metrics-token")
BUNDLE_FILES = ("database.dump", "originals.tar")
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]*")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")


def restricted_directory(path: Path) -> None:
    if not path.is_dir() or path.is_symlink() or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Use a real private directory with mode 0700")


def secret_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing or unsafe mounted secret")
    with path.open("rb") as stream:
        raw = stream.read(66)
    if not re.fullmatch(rb"[0-9a-f]{64}\n?", raw):
        raise ValueError("Invalid mounted secret format")
    return raw.strip().decode("ascii")


def run_command(command: list[str], **kwargs):
    # No command contains a secret value; only safe names and file paths.
    return subprocess.run(command, check=True, cwd=ROOT, **kwargs)


def hostname_check(host: str) -> None:
    if not HOST.fullmatch(host):
        raise ValueError("Use an exact DNS host name or IPv4 address")


def generate_secrets(directory: Path, host: str, self_signed: bool) -> None:
    hostname_check(host)
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    restricted_directory(directory)
    if any(directory.iterdir()):
        raise ValueError("Secret directory is not empty; will not overwrite credentials")
    for name in SECRET_NAMES:
        path = directory / name
        with path.open("x", encoding="ascii") as stream:
            os.chmod(path, 0o400)
            stream.write(secrets.token_hex(32) + "\n")
        # Compose file secrets preserve host file permissions. Protect the
        # parent directory (0700); mounted files must be readable by their
        # non-root container service identities.
        os.chmod(path, 0o444)
    if self_signed:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            san = f"DNS:{host}"
        else:
            san = f"IP:{address}"
        with tempfile.TemporaryDirectory(dir=directory) as temporary:
            temp = Path(temporary)
            run_command([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256",
                "-nodes", "-days", "30", "-subj", f"/CN={host}", "-addext",
                f"subjectAltName={san}", "-keyout", str(temp / "key"), "-out", str(temp / "cert"),
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for source, name in [("key", "tls-key.pem"), ("cert", "tls-cert.pem")]:
                dest = directory / name
                with dest.open("xb") as stream:
                    stream.write((temp / source).read_bytes())
                os.chmod(dest, 0o444)


def validate_secrets(directory: Path, host: str) -> None:
    restricted_directory(directory)
    hostname_check(host)
    values = [secret_file(directory / name) for name in SECRET_NAMES]
    if len(set(values)) != len(values):
        raise ValueError("All deployment secrets must be distinct")
    # Local Compose ignores requested uid/gid on file-backed secrets.
    # A restrictive parent + world-readable mounted files is intentional.
    for name in (*SECRET_NAMES, "tls-cert.pem", "tls-key.pem"):
        path = directory / name
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) != 0o444:
            raise ValueError("Each mounted file must be a regular mode 0444 file in the private directory")
    cert, key = directory / "tls-cert.pem", directory / "tls-key.pem"
    run_command(["openssl", "x509", "-in", str(cert), "-noout", "-checkend", "604800"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        check = "-checkhost"
    else:
        check = "-checkip"
    # OpenSSL hostname check output is not relied on as a boolean:
    # some OpenSSL releases exit 0 even when checkhost reports a mismatch.
    checked = run_command(["openssl", "x509", "-in", str(cert), "-noout", check, host],
                          capture_output=True, text=True)
    if "does match" not in checked.stdout:
        raise ValueError("TLS certificate does not match the configured host")
    public = run_command(["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"],
                         capture_output=True).stdout
    private_public = run_command(["openssl", "pkey", "-in", str(key), "-pubout", "-passin", "pass:"],
                                 capture_output=True).stdout
    if public != private_public:
        raise ValueError("TLS certificate and private key do not match")


class Compose:
    def __init__(self, env_file: Path, project: str):
        if not PROJECT.fullmatch(project) or project == "dataguard":
            raise ValueError("Choose a production project name distinct from development")
        if not env_file.is_file():
            raise ValueError("Production environment file is missing")
        self.command = ["docker", "compose", "--env-file", str(env_file),
                        "-f", str(ROOT / "compose.production.yaml"), "-p", project]

    def run(self, *args: str, **kwargs):
        return run_command(self.command + list(args), **kwargs)

    def db(self, executable: str, *args: str, **kwargs):
        # The DB owner's secret is scoped to the command in the DB container.
        # No DB password appears in docker exec arguments or stdout.
        return self.run(
            "exec", "-T", "db", "sh", "-ec",
            'export PGPASSWORD="$(cat /run/secrets/db_owner_password)"; exec "$@"',
            "sh", executable, "-h", "127.0.0.1", "-U", "dataguard_owner", "-d", "dataguard",
            *args, **kwargs,
        )

    def sql(self, statement: str) -> str:
        return self.db("psql", "-X", "-v", "ON_ERROR_STOP=1", "-tAc", statement,
                       capture_output=True, text=True).stdout.strip()

    def storage(self, operation: str, **kwargs):
        return self.run("run", "--rm", "--no-deps", "-T", "maintenance",
                        "python", "-m", "dataguard.operations.storage", operation, **kwargs)

    def require_maintenance(self) -> None:
        running = set(self.run("ps", "--status", "running", "--services",
                               capture_output=True, text=True).stdout.split())
        if "db" not in running or running - {"db", "prometheus"}:
            raise ValueError("Stop web/API/worker/scheduler and other writers; keep DB running")
        if self.sql(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND pid <> pg_backend_pid() AND backend_type = 'client backend' "
            "AND usename IN ('dataguard_app','dataguard_owner')"
        ) != "0":
            raise ValueError("Database still has runtime/owner connections; quiesce writers")


def fingerprint(path: Path) -> dict[str, int | str]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Backup component is missing or unsafe")
    with path.open("rb") as stream:
        return {"sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
                "size": path.stat().st_size}


def verify_bundle(directory: Path) -> dict:
    manifest = directory / "manifest.json"
    if directory.is_symlink() or manifest.is_symlink() or not manifest.is_file():
        raise ValueError("Backup manifest is missing or unsafe")
    with manifest.open("rb") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("Backup manifest exceeds limit")
    record = json.loads(raw)
    if (
        not isinstance(record, dict) or record.get("format") != FORMAT
        or record.get("schema") != SCHEMA or set(record.get("files", {})) != set(BUNDLE_FILES)
    ):
        raise ValueError("Unsupported backup format or schema")
    for name in BUNDLE_FILES:
        if fingerprint(directory / name) != record["files"][name]:
            raise ValueError("Backup component size or checksum mismatch")
    return record


def create_backup(compose: Compose, directory: Path) -> None:
    compose.require_maintenance()
    if compose.sql("SELECT version_num FROM alembic_version") != SCHEMA:
        raise ValueError("Backup requires the expected migrated schema")
    if directory.exists() or directory.is_symlink():
        raise ValueError("Backup destination already exists")
    directory.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    restricted_directory(directory.parent)
    # Private staging; a partial or corrupted bundle is never published.
    with tempfile.TemporaryDirectory(prefix=".dataguard-backup-", dir=directory.parent) as temp:
        staging = Path(temp) / "bundle"
        staging.mkdir(mode=0o700)
        with (staging / "database.dump").open("xb") as output:
            os.chmod(staging / "database.dump", 0o600)
            compose.db("pg_dump", "-Fc", "--no-owner", "--no-acl", stdout=output)
            output.flush()
            os.fsync(output.fileno())
        with (staging / "originals.tar").open("xb") as output:
            os.chmod(staging / "originals.tar", 0o600)
            compose.storage("export", stdout=output)
            output.flush()
            os.fsync(output.fileno())
        manifest = {"format": FORMAT, "schema": SCHEMA,
                    "created_at": datetime.now(UTC).isoformat(),
                    "files": {name: fingerprint(staging / name) for name in BUNDLE_FILES}}
        with (staging / "manifest.json").open("x", encoding="utf-8") as output:
            os.chmod(staging / "manifest.json", 0o600)
            json.dump(manifest, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        verify_bundle(staging)
        if directory.exists():
            raise ValueError("Backup destination already exists")
        os.rename(staging, directory)
        for item in (directory, directory.parent):
            fd = os.open(item, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


def restore_backup(compose: Compose, directory: Path) -> None:
    verify_bundle(directory)
    compose.require_maintenance()
    if compose.sql(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public'"
    ) != "0":
        raise ValueError("Restore target DB is not fresh; no tables or other objects may exist")
    compose.storage("empty")
    # Inspect the custom archive before any database changes.
    with (directory / "database.dump").open("rb") as source:
        compose.run("exec", "-T", "db", "pg_restore", "--list", stdin=source, stdout=subprocess.DEVNULL)
    with (directory / "database.dump").open("rb") as source:
        compose.db("pg_restore", "--single-transaction", "--exit-on-error", "--no-owner",
                   "--no-acl", stdin=source)
    if compose.sql("SELECT version_num FROM alembic_version") != SCHEMA:
        raise ValueError("Restored schema did not match the manifest; do not start services")
    with (directory / "originals.tar").open("rb") as source:
        compose.storage("restore", stdin=source)
    compose.storage("check")
    # Keep restored history, but never replay pre-disaster approval intent.
    compose.sql("BEGIN; " + RECOVERY_RESET_SQL +
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER "
        "ON TABLE alembic_version FROM dataguard_app; "
        "GRANT SELECT ON TABLE alembic_version TO dataguard_app; COMMIT;")


RECOVERY_RESET_SQL = """
TRUNCATE auth_sessions, processing_nodes;
UPDATE workspace_invitations SET revoked_at=clock_timestamp()
WHERE accepted_at IS NULL AND revoked_at IS NULL;
WITH cancelled AS (
    UPDATE processing_jobs
    SET status='cancelled', finished_at=clock_timestamp(), result=NULL,
        error_code='recovery_review_required', lease_token=NULL, lease_until=NULL,
        payload='{}'::jsonb, upload_bytes=NULL
    WHERE kind='approve' AND status IN ('queued','running')
    RETURNING id, workspace_id
)
INSERT INTO audit_events(id, workspace_id, actor, action, entity_type, entity_id, details)
SELECT gen_random_uuid(), workspace_id, 'restore-operator', 'job_cancelled',
       'processing_job', id, jsonb_build_object('reason','recovery_review_required')
FROM cancelled;
UPDATE processing_jobs SET lease_until=clock_timestamp() WHERE status='running';
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.production")
    parser.add_argument("--project", default="dataguard-production")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init-secrets", "preflight"):
        p = commands.add_parser(name)
        p.add_argument("--secrets-dir", type=Path, default=ROOT / "production-secrets")
        p.add_argument("--host", default="localhost")
        if name == "init-secrets":
            p.add_argument("--self-signed", action="store_true",
                           help="Explicit local smoke certificate, not publicly trusted")
    for name in ("backup", "verify", "restore"):
        p = commands.add_parser(name)
        p.add_argument("directory", type=Path)
        if name == "backup":
            p.add_argument("--confirm-maintenance", action="store_true")
        if name == "restore":
            p.add_argument("--confirm-fresh-target", action="store_true")
    for name in ("check-orphans", "prune-orphans"):
        p = commands.add_parser(name)
        p.add_argument("--confirm-maintenance", action="store_true")
        if name == "prune-orphans":
            p.add_argument("--confirm-delete-unreferenced", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "init-secrets":
            generate_secrets(args.secrets_dir.absolute(), args.host, args.self_signed)
        elif args.command == "preflight":
            validate_secrets(args.secrets_dir.absolute(), args.host)
            compose = Compose(args.env_file.resolve(), args.project)
            config = json.loads(compose.run("config", "--format", "json", capture_output=True).stdout)
            if config["services"]["api"]["environment"]["DATAGUARD_PUBLIC_HOST"] != args.host:
                raise ValueError("Preflight host must match the resolved Compose public host")
            for secret_name, filename in zip(
                ("db_admin_password", "db_owner_password", "db_app_password",
                 "metrics_token", "tls_cert", "tls_key"),
                (*SECRET_NAMES, "tls-cert.pem", "tls-key.pem"),
                strict=True,
            ):
                if Path(config["secrets"][secret_name]["file"]).resolve() != (args.secrets_dir / filename).resolve():
                    raise ValueError("Preflight secret directory does not match resolved Compose files")
            compose.run("config", "--quiet")
        elif args.command == "verify":
            verify_bundle(args.directory.absolute())
        elif args.command == "backup":
            if not args.confirm_maintenance:
                raise ValueError("Explicitly confirm maintenance downtime first")
            create_backup(Compose(args.env_file.resolve(), args.project), args.directory.absolute())
        elif args.command in ("check-orphans", "prune-orphans"):
            if not args.confirm_maintenance:
                raise ValueError("Explicitly confirm maintenance downtime first")
            if args.command == "prune-orphans" and not args.confirm_delete_unreferenced:
                raise ValueError("Explicitly confirm removal of verified unreferenced originals")
            compose = Compose(args.env_file.resolve(), args.project)
            compose.require_maintenance()
            compose.storage("orphans" if args.command == "check-orphans" else "prune-orphans")
        elif args.command == "restore":
            if not args.confirm_fresh_target:
                raise ValueError("Explicitly confirm a fresh, isolated restore target")
            restore_backup(Compose(args.env_file.resolve(), args.project), args.directory.absolute())
        print(json.dumps({"status": "pass", "operation": args.command}))
    except (OSError, ValueError, subprocess.CalledProcessError, TypeError, KeyError) as exc:
        if isinstance(exc, ValueError) and type(exc) is ValueError:
            print(str(exc), file=sys.stderr)
        else:
            print("Operation failed; inspect service status locally. No automatic restart.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
