"""Network-safety helpers for user-configured provider endpoints.

FastTexture is local-first: provider base URLs are user supplied only for the
custom OpenAI-compatible provider, and result URLs returned by a provider are
downloaded only over HTTPS with basic SSRF/file-size guards.
"""
from __future__ import annotations

import ipaddress
import socket
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..core.errors import ProviderError, ValidationError

MAX_REMOTE_IMAGE_BYTES = 32 * 1024 * 1024  # 32 MB cap on fetched result images


def validate_base_url(raw: str) -> str:
    """Validate + normalize a user-configured provider base URL.

    Rules:
    - only http/https, never credentials in the URL, no query/fragment;
    - plain http is allowed only for loopback hosts (localhost / 127.0.0.1 / ::1)
      so local proxies (Ollama, LM Studio, OmniRoute, LiteLLM) work;
    - link-local/metadata and unspecified addresses are rejected.
    """
    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        raise ValidationError("base URL is required")
    if len(text) > 500:
        raise ValidationError("base URL is too long")
    if any(ch.isspace() or ch in "\x00\r\n" for ch in text):
        raise ValidationError("base URL must not contain whitespace or control characters")
    parts = urlsplit(text)
    scheme = (parts.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ValidationError("base URL must start with https:// (or http:// for localhost)")
    if not parts.hostname:
        raise ValidationError("base URL needs a host (e.g. https://api.example.com/v1)")
    if parts.username is not None or parts.password is not None:
        raise ValidationError("base URL must not contain credentials — put the API key in the key field")
    if parts.query or parts.fragment:
        raise ValidationError("base URL must not contain a query string or fragment")
    host = parts.hostname.lower()
    loopback = host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".localhost")
    if scheme == "http" and not loopback:
        raise ValidationError("plain http is only allowed for localhost endpoints; use https://")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            raise ValidationError("base URL points at a disallowed address (link-local/metadata)")
        if ip.is_loopback and not loopback:
            loopback = True
    port = parts.port
    if port is not None and not (0 < port < 65536):
        raise ValidationError("base URL has an invalid port")
    netloc = parts.netloc
    path = parts.path.rstrip("/")
    return f"{scheme}://{netloc}{path}"


def _host_is_public(host: str) -> bool:
    """False for localhost / private / link-local / reserved destinations."""
    h = host.strip("[]").lower()
    if not h or h == "localhost" or h.endswith(".localhost") or h.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(h)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                    or ip.is_multicast or ip.is_unspecified)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(h, None)
    except OSError:
        return True  # cannot resolve locally; the HTTPS fetch itself will fail
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            return False
    return True


def safe_download(client: httpx.Client, url: str, *,
                  max_bytes: int = MAX_REMOTE_IMAGE_BYTES) -> bytes:
    """Download a provider result image over HTTPS with basic SSRF/size guards."""
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ProviderError("provider returned an image URL that is not https")
    parts = urlsplit(url)
    if parts.username is not None or parts.password is not None:
        raise ProviderError("provider returned a result URL with credentials")
    if not parts.hostname or not _host_is_public(parts.hostname):
        raise ProviderError("provider returned a result URL pointing at a local/private host")
    try:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise ProviderError(f"result image from provider exceeds {max_bytes // (1 << 20)} MB")
                chunks.append(chunk)
            return b"".join(chunks)
    except ProviderError:
        raise
    except Exception as exc:  # noqa: BLE001 - converted by caller via http_error
        raise ProviderError(f"could not download provider result image: {type(exc).__name__}") from exc


def image_mime(data: bytes, default: str = "image/png") -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return default


def looks_like_image(data: bytes) -> bool:
    if not data or len(data) < 12:
        return False
    return (data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff"
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def read_ref_bytes(path: str | Path) -> tuple[str, bytes]:
    p = Path(path)
    if not p.is_file():
        raise ProviderError(f"reference image missing: {p.name}")
    import mimetypes

    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return mime, p.read_bytes()
