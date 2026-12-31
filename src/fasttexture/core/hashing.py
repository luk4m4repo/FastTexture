"""Content hashing and canonical serialization.

Every paid provider call is keyed by a content hash of its full request
(prompt, references, seed, parameters, provider, model).  The hash is used
as an idempotency key: if a job with the same key already completed, the
provider is never called again for it.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

CHUNK = 1 << 20


def canonical_json(value: Any) -> str:
    """Serialize *value* to a stable JSON string (sorted keys, no whitespace)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_fallback)


def _fallback(value: Any) -> str:
    return str(value)


def content_hash(*parts: Any) -> str:
    """sha256 over the canonical JSON of *parts* (each part serialized in order)."""
    h = hashlib.sha256()
    for part in parts:
        h.update(canonical_json(part).encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()


def file_hash(path: str | Path) -> str:
    """Chunked sha256 of a file's bytes."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def short(value: str, n: int = 12) -> str:
    return value[:n]
