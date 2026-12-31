"""Typed errors and provider-error sanitization.

Provider failures must never leak secrets (API keys, Authorization headers)
into run artifacts, logs or API responses.  Everything user-visible goes
through :func:`sanitize`.
"""
from __future__ import annotations

import re
from typing import Any

# Patterns that look like credentials and must never be shown.
_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(api[_-]?key|apikey|token|secret|password|authorization)\s*[=:]\s*\S+"),
    re.compile(r"(?i)\b(bearer|key)\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{16,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
]

MAX_MESSAGE = 400


class FastTextureError(Exception):
    """Base class for all FastTexture errors."""

    def __init__(self, message: str, *, retryable: bool = False, detail: Any = None) -> None:
        super().__init__(sanitize(message))
        self.message = sanitize(message)
        self.retryable = retryable
        self.detail = detail


class ProviderError(FastTextureError):
    """A provider call failed.  The message is already sanitized."""

    def __init__(self, message: str, *, provider: str = "", retryable: bool = False, detail: Any = None) -> None:
        super().__init__(message, retryable=retryable, detail=detail)
        self.provider = provider


class BudgetExceeded(FastTextureError):
    """The run's paid-call or cost budget would be exceeded."""


class StateError(FastTextureError):
    """An action is not allowed in the current state."""


class ValidationError(FastTextureError):
    """Input data failed validation (mesh, registration, upload, ...)."""


class PathJailError(FastTextureError):
    """A path escaped the workspace jail."""


def sanitize(text: Any, limit: int = MAX_MESSAGE) -> str:
    """Redact credential-looking substrings and cap the length."""
    s = "" if text is None else str(text)
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[redacted]", s)
    # Strip absolute local paths down to something harmless.
    s = re.sub(r"[A-Za-z]:\\[^\s\"']+", "[path]", s)
    s = re.sub(r"(?<![\w:/])/home/[^\s\"']+", "[path]", s)
    s = re.sub(r"(?<![\w:/])/Users/[^\s\"']+", "[path]", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    return s
