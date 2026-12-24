"""Fingerprint the precise normalized inputs evaluated by a validation run."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict

from dataguard.ingestion.types import MappingSpec, NormalizedRow


def staging_digest(
    mapping: MappingSpec, rows: Sequence[NormalizedRow], *, feed_mode: str, source_sha256: str
) -> str:
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            [feed_mode, source_sha256, mapping.model_dump(mode="json")],
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode()
    )
    digest.update(b"\n")
    for row in sorted(rows, key=lambda item: item.source_row):
        payload = [row.source_row, row.values, [asdict(finding) for finding in row.findings]]
        digest.update(
            json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
        )
        digest.update(b"\n")
    return digest.hexdigest()
