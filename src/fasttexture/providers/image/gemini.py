"""Direct Gemini image provider (Nano Banana 3) via ``GEMINI_API_KEY``.

Real HTTP through httpx with timeouts; errors are sanitized before they
leave this module.  Multiple base64 reference images, seed / aspect /
imageSize are supported.
"""
from __future__ import annotations

import os
from typing import Any

import httpx

from ...core.errors import ProviderError
from ..base import (
    DEFAULT_TIMEOUT,
    ImageProvider,
    ImageRequest,
    ImageResult,
    ProviderCall,
    build_generate_payload,
    cost_per_image,
    extract_images,
    http_error,
    now_iso,
    refs_digest,
)

ENV_KEY = "GEMINI_API_KEY"
BASE_URL = os.environ.get(
    "FASTTEXTURE_GEMINI_BASE_URL", "https://generativelanguage.googleapis.com"
).rstrip("/")
DEFAULT_MODEL = os.environ.get("FASTTEXTURE_GEMINI_MODEL", "gemini-nano-banana-3")


class GeminiImageProvider(ImageProvider):
    name = "gemini"
    paid = True

    def __init__(self, *, api_key: str | None = None, model: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT, transport: httpx.BaseTransport | None = None) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get(ENV_KEY, "")
        self.model = model or DEFAULT_MODEL
        self.timeout = timeout
        self._transport = transport

    def available(self) -> bool:
        return bool(self.api_key)

    def generate(self, req: ImageRequest) -> ImageResult:
        if not self.available():
            raise ProviderError("gemini: no API key configured", provider=self.name)
        url = f"{BASE_URL}/models/{self.model}:generateContent"
        payload = build_generate_payload(req)
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        prov: dict[str, Any] = {
            "provider": self.name, "model": self.model, "seed": req.seed,
            "kind": req.kind, "view": req.view, "ai": True, "paid": True,
            "cost_usd": cost_per_image(), "at": now_iso(),
            "refs_sha": refs_digest(list(req.refs)), "aspect": req.aspect,
            "image_size": req.image_size,
        }
        try:
            with ProviderCall(prov), httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                resp = client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except ProviderError:
            raise
        except Exception as exc:  # httpx errors, JSON errors, ...
            raise http_error(self.name, exc, url=url) from exc

        images = extract_images(data)
        if not images:
            raise ProviderError("gemini: response contained no image data", provider=self.name,
                                detail=str(data)[:300])
        blob, mime = images[0]
        prov["response_request_id"] = _request_id(data)
        return ImageResult(data=blob, mime=mime, provenance=prov, paid=True,
                           cost_usd=prov["cost_usd"])


def _request_id(data: Any) -> str:
    if isinstance(data, dict):
        for key in ("responseId", "response_id"):
            if data.get(key):
                return str(data[key])
        meta = data.get("usageMetadata") or {}
        if isinstance(meta, dict):
            for key in ("responseId", "response_id"):
                if meta.get(key):
                    return str(meta[key])
    return ""
