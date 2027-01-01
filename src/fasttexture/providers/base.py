"""Provider contracts: typed requests/results, provenance, sanitized errors.

Pipeline logic never contains provider-specific HTTP code; adapters expose a
small typed interface and return images plus provenance.  All refs are local
files — no endpoint ever fetches an arbitrary URL supplied by the user.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import mimetypes
import os
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.errors import ProviderError, sanitize

DEFAULT_TIMEOUT = 90.0


def now_iso() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def cost_per_image() -> float:
    """Estimated cost per paid image call (operator-configurable, default 0)."""
    try:
        return max(0.0, float(os.environ.get("FASTTEXTURE_COST_PER_IMAGE", "0")))
    except ValueError:
        return 0.0


@dataclass
class ImageRequest:
    prompt: str
    refs: list[Path] = field(default_factory=list)     # local files only
    seed: int = 0
    aspect: str = "1:1"
    image_size: str = "1024x1024"
    kind: str = "view"                                  # style_sheet | view
    view: str = ""
    meta: dict[str, Any] = field(default_factory=dict)  # demo provider hints etc.


@dataclass
class ImageResult:
    data: bytes = b""
    mime: str = "image/png"
    provenance: dict[str, Any] = field(default_factory=dict)
    paid: bool = False
    cost_usd: float = 0.0
    pending: bool = False          # manual web job created, no image yet
    job_dir: str | None = None  # workspace-relative job folder (web_manual)


@dataclass
class PBRRequest:
    view: str
    image_path: Path               # accepted generated view (local)
    guide_paths: dict[str, Path]   # clay / normal / depth / mask / material_id
    materials: list[dict[str, Any]]
    seed: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class PBRResult:
    channels: dict[str, Any] = field(default_factory=dict)   # name → np.ndarray
    provenance: dict[str, Any] = field(default_factory=dict)
    paid: bool = False
    cost_usd: float = 0.0


class ImageProvider(ABC):
    name: str = "base"
    paid: bool = False

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def generate(self, req: ImageRequest) -> ImageResult: ...

    def estimate_cost(self) -> float:
        """Estimated USD cost of one call (used for budget checks)."""
        return cost_per_image() if self.paid else 0.0


class PBRProvider(ABC):
    name: str = "base"
    paid: bool = False

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def generate(self, req: PBRRequest) -> PBRResult: ...


# --------------------------------------------------------------------------- #
# Shared payload helpers (Gemini-style generateContent)
# --------------------------------------------------------------------------- #
def file_part(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"inlineData": {"mimeType": mime, "data": data}}


_PIXEL_SIZE_RE = re.compile(r"^\s*(\d+)\s*[xX×]\s*(\d+)\s*$")


def image_config(req: ImageRequest) -> dict[str, str]:
    """Build Gemini ``imageConfig`` without the illegal aspect+size combo.

    Gemini accepts an aspect ratio together with a resolution tier (1K/2K/4K),
    but when ``imageSize`` is custom pixel dimensions (e.g. ``1024x1024``) the
    aspect ratio is implied by those dimensions and sending it is a 400 error.
    """
    size = (req.image_size or "").strip()
    aspect = (req.aspect or "").strip()
    cfg: dict[str, str] = {}
    if size:
        m = _PIXEL_SIZE_RE.match(size)
        if m:
            cfg["imageSize"] = f"{int(m.group(1))}x{int(m.group(2))}"
        else:
            cfg["imageSize"] = size
            if aspect:
                cfg["aspectRatio"] = aspect
    elif aspect:
        cfg["aspectRatio"] = aspect
    return cfg


def build_generate_payload(req: ImageRequest, *, include_image_config: bool = True) -> dict[str, Any]:
    parts: list[dict[str, Any]] = [{"text": req.prompt}]
    for ref in req.refs:
        if not Path(ref).exists():
            raise ProviderError(f"reference image missing: {Path(ref).name}")
        parts.append(file_part(ref))
    gen: dict[str, Any] = {"responseModalities": ["IMAGE"]}
    if req.seed:
        gen["seed"] = int(req.seed)
    if include_image_config:
        cfg = image_config(req)
        if cfg:
            gen["imageConfig"] = cfg
    return {"contents": [{"role": "user", "parts": parts}], "generationConfig": gen}


def extract_images(payload: Any) -> list[tuple[bytes, str]]:
    """Defensively walk a generateContent response for inline image bytes."""
    found: list[tuple[bytes, str]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("inlineData", "inline_data"):
                val = node.get(key)
                if isinstance(val, dict) and val.get("data"):
                    mime = val.get("mimeType") or val.get("mime_type") or "image/png"
                    try:
                        found.append((base64.b64decode(val["data"]), str(mime)))
                    except (ValueError, TypeError):
                        continue
            for key in ("imageBytes", "image_bytes"):
                if isinstance(node.get(key), str):
                    try:
                        found.append((base64.b64decode(node[key]), "image/png"))
                    except (ValueError, TypeError):
                        continue
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(payload)
    # de-duplicate while keeping order
    seen: set[bytes] = set()
    out = []
    for blob, mime in found:
        if blob in seen:
            continue
        seen.add(blob)
        out.append((blob, mime))
    return out


def http_error(provider: str, exc: Exception, *, url: str = "", secret: str = "") -> ProviderError:
    """Convert an httpx failure into a sanitized ProviderError.

    ``secret`` is an exact credential value to redact in addition to the
    pattern-based sanitization (some relays echo the presented key in errors).
    """
    def _clean(text: Any) -> str:
        s = "" if text is None else str(text)
        if secret:
            s = s.replace(secret, "[redacted]")
        return sanitize(s)

    try:
        import httpx
    except ImportError:  # pragma: no cover
        return ProviderError(f"{provider}: {_clean(exc)}", provider=provider, retryable=True)

    if isinstance(exc, httpx.TimeoutException):
        return ProviderError(f"{provider}: request timed out", provider=provider, retryable=True)
    if isinstance(exc, httpx.HTTPStatusError):
        resp = exc.response
        body = _clean(resp.text)[:300]
        retryable = resp.status_code in {408, 429, 500, 502, 503, 504}
        return ProviderError(
            f"{provider}: HTTP {resp.status_code} — {body}", provider=provider, retryable=retryable,
        )
    if isinstance(exc, httpx.HTTPError):
        return ProviderError(f"{provider}: {type(exc).__name__} — {_clean(exc)}",
                             provider=provider, retryable=True)
    return ProviderError(f"{provider}: {_clean(exc)}", provider=provider, retryable=False)


class ProviderCall:
    """Context manager that times a call and records latency in provenance."""

    def __init__(self, provenance: dict[str, Any]) -> None:
        self.provenance = provenance
        self._t0 = 0.0

    def __enter__(self) -> ProviderCall:
        self._t0 = time.monotonic()
        self.provenance.setdefault("at", now_iso())
        return self

    def __exit__(self, *exc: Any) -> None:
        self.provenance["latency_ms"] = int((time.monotonic() - self._t0) * 1000)


def refs_digest(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in paths:
        try:
            h.update(Path(p).read_bytes())
        except OSError:
            h.update(str(p).encode())
    return h.hexdigest()[:16]
