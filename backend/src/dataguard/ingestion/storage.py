"""Local, content-addressed original file storage. No user-derived paths."""

import hashlib
import os
import tempfile
from pathlib import Path

from dataguard.ingestion.types import IngestionError, PreparedFile


def store_original(root: Path, prepared: PreparedFile) -> str:
    digest = hashlib.sha256(prepared.data).hexdigest()
    if digest != prepared.sha256:
        raise IngestionError("checksum_mismatch", "Prepared bytes failed their checksum")
    key = f"sha256/{digest[:2]}/{digest[2:]}"
    destination = root / key
    temporary: Path | None = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(prepared.data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            # A concurrent upload must never overwrite already stored bytes.
            os.link(temporary, destination)
        except FileExistsError:
            if destination.is_symlink() or not destination.is_file():
                raise IngestionError(
                    "storage_conflict", "Existing storage entry is not a regular file"
                ) from None
            with destination.open("rb") as existing:
                if existing.read(len(prepared.data) + 1) != prepared.data:
                    raise IngestionError(
                        "storage_conflict", "Stored original differs from checksum"
                    ) from None
        return key
    except OSError:
        raise IngestionError("storage_error", "Could not preserve original file") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                raise IngestionError(
                    "storage_error", "Could not clean temporary original"
                ) from None
