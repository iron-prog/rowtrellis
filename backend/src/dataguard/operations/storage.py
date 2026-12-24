"""Content-addressed original-file export/import for maintenance backups."""

import argparse
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import Connection, select
from sqlalchemy.exc import SQLAlchemyError

from dataguard.config import Settings
from dataguard.db import build_engine, database_ready
from dataguard.ingestion.storage import sync_directory
from dataguard.ingestion.types import MAX_FILE_BYTES
from dataguard.models import Submission

References = dict[str, tuple[str, int]]
KEY = re.compile(r"sha256/[0-9a-f]{2}/[0-9a-f]{62}")


def storage_ready(root: Path) -> bool:
    return root.is_dir() and not root.is_symlink() and os.access(root, os.R_OK | os.W_OK | os.X_OK)


def references(conn: Connection) -> References:
    result: References = {}
    for key, digest, size in conn.execute(
        select(Submission.storage_key, Submission.sha256, Submission.byte_size).distinct()
    ):
        ident = (str(digest), int(size))
        if (
            not KEY.fullmatch(key)
            or key != f"sha256/{digest[:2]}/{digest[2:]}"
            or not 0 < size <= MAX_FILE_BYTES
            or (key in result and result[key] != ident)
        ):
            raise ValueError("Invalid original-file reference")
        result[key] = ident
    return result


def verified_bytes(root: Path, key: str, digest: str, size: int) -> bytes:
    if not KEY.fullmatch(key) or not 0 < size <= MAX_FILE_BYTES:
        raise ValueError("Invalid original-file reference")
    path = root / key
    if (
        root.is_symlink()
        or (root / "sha256").is_symlink()
        or path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
    ):
        raise ValueError("Missing or unsafe original-file path")
    with path.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Original file integrity check failed")
    return data


def check_originals(root: Path, expected: References) -> None:
    for key, (digest, size) in expected.items():
        verified_bytes(root, key, digest, size)


def export_originals(root: Path, expected: References, stream: BinaryIO) -> None:
    # Only committed, DB-referenced originals are required for restoration.
    with tarfile.open(fileobj=stream, mode="w|", format=tarfile.USTAR_FORMAT) as archive:
        for key, (digest, size) in sorted(expected.items()):
            data = verified_bytes(root, key, digest, size)
            info = tarfile.TarInfo(key)
            info.size = len(data)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(data))


def require_empty(root: Path) -> None:
    if not storage_ready(root) or any(root.iterdir()):
        raise ValueError("Restoration requires a fresh, writable original-file volume")


def restore_originals(root: Path, expected: References, stream: BinaryIO) -> None:
    require_empty(root)
    # Avoid extract()/extractall(): only expected regular file members are allowed.
    # Stage within the fresh volume and atomically publish after every hash matches.
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=root) as location:
        stage = Path(location)
        (stage / "sha256").mkdir(mode=0o700)
        seen: set[str] = set()
        with tarfile.open(fileobj=stream, mode="r|", errorlevel=2) as archive:
            for member in archive:
                key = member.name
                if (
                    not KEY.fullmatch(key)
                    or key not in expected
                    or key in seen
                    or member.type != tarfile.REGTYPE
                ):
                    raise ValueError("Unexpected original-file archive member")
                digest, size = expected[key]
                if member.size != size or not 0 < size <= MAX_FILE_BYTES:
                    raise ValueError("Original-file archive size mismatch")
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError("Original-file archive member missing")
                with source:
                    data = source.read(size + 1)
                if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError("Original-file archive integrity check failed")
                target = stage / key
                target.parent.mkdir(mode=0o700, exist_ok=True)
                with target.open("xb") as output:
                    os.chmod(target, 0o600)
                    output.write(data)
                    output.flush()
                    os.fsync(output.fileno())
                sync_directory(target.parent)
                seen.add(key)
        if seen != set(expected):
            raise ValueError("Original-file archive is incomplete")
        sync_directory(stage / "sha256")
        if set(root.iterdir()) != {stage}:
            raise ValueError("Original-file volume changed during restoration")
        os.rename(stage / "sha256", root / "sha256")
        sync_directory(root)


def reconcile_originals(root: Path, expected: References, *, prune: bool = False) -> dict[str, int]:
    """Maintenance only; caller must quiesce ALL writers and hold a verified backup."""
    if not storage_ready(root):
        raise ValueError("Original volume unavailable")
    check_originals(root, expected)
    tree = root / "sha256"
    if not tree.exists():
        if tree.is_symlink():
            raise ValueError("Unsafe original directory")
        return {"referenced": len(expected), "orphans": 0, "orphan_bytes": 0, "deleted": 0}
    if tree.is_symlink() or not tree.is_dir():
        raise ValueError("Unsafe original directory")
    candidates = []
    skipped = 0
    size = 0
    # Validate the entire candidate set before unlinking any file. Never
    # follow links or remove temp/unknown files.
    for directory in tree.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Unsafe original directory")
        if not re.fullmatch(r"[0-9a-f]{2}", directory.name):
            skipped += 1
            continue
        for path in directory.iterdir():
            if path.is_symlink() or not path.is_file():
                raise ValueError("Unsafe original file")
            key = path.relative_to(root).as_posix()
            if not KEY.fullmatch(key):
                skipped += 1
                continue
            if key in expected:
                continue
            length = path.stat().st_size
            verified_bytes(root, key, directory.name + path.name, length)
            candidates.append(path)
            size += length
    if prune:
        for path in candidates:
            path.unlink()
        for directory in {path.parent for path in candidates}:
            sync_directory(directory)
    return {
        "referenced": len(expected),
        "orphans": len(candidates),
        "orphan_bytes": size,
        "deleted": len(candidates) if prune else 0,
        "skipped": skipped,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation", choices=["check", "empty", "export", "restore", "orphans", "prune-orphans"]
    )
    args = parser.parse_args()
    try:
        settings = Settings()
        if args.operation == "empty":
            require_empty(settings.storage_dir)
            return
        engine = build_engine(settings)
        try:
            if not database_ready(engine):
                raise ValueError("Database schema unavailable")
            with engine.connect() as conn:
                expected = references(conn)
            if args.operation == "check":
                check_originals(settings.storage_dir, expected)
            elif args.operation == "export":
                export_originals(settings.storage_dir, expected, sys.stdout.buffer)
            elif args.operation in ("orphans", "prune-orphans"):
                print(
                    json.dumps(
                        reconcile_originals(
                            settings.storage_dir, expected, prune=args.operation == "prune-orphans"
                        )
                    )
                )
            else:
                restore_originals(settings.storage_dir, expected, sys.stdin.buffer)
        finally:
            engine.dispose()
    except (OSError, ValueError, SQLAlchemyError, tarfile.TarError):
        # Do not expose private identifiers/paths or database connection details.
        raise SystemExit("Original-file maintenance failed; check volume, DB and archive") from None


if __name__ == "__main__":
    main()
