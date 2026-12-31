"""OpenCode image provider — the same native Gemini payload, sent to
OpenCode's inference endpoint with ``OPENCODE_API_KEY``."""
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

ENV_KEY = "OPENCODE_API_KEY"
URL = os.environ.get(
    "FASTTEXTURE_OPENCODE_URL",
    "https://opencode.ai/inference/google/v1beta/models/gemini-nano-banana-3:generateContent",
)
MODEL = os.environ.get("FASTTEXTURE_OPENCODE_MODEL", "gemini-nano-banana-3")


class OpencodeImageProvider(ImageProvider):
    name = "opencode"
    paid = True

    def __init__(self, *, api_key: str | None = None, url: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT, transport: httpx.BaseTransport | None = None) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get(ENV_KEY, "")
        self.url = url or URL
        self.timeout = timeout
        self._transport = transport

    def available(self) -> bool:
        return bool(self.api_key)

    def generate(self, req: ImageRequest) -> ImageResult:
        if not self.available():
            raise ProviderError("opencode: no API key configured", provider=self.name)
        payload = build_generate_payload(req)
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        prov: dict[str, Any] = {
            "provider": self.name, "model": MODEL, "seed": req.seed,
            "kind": req.kind, "view": req.view, "ai": True, "paid": True,
            "cost_usd": cost_per_image(), "at": now_iso(),
            "refs_sha": refs_digest(list(req.refs)), "aspect": req.aspect,
            "image_size": req.image_size,
        }
        try:
            with ProviderCall(prov), httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                resp = client.post(self.url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except ProviderError:
            raise
        except Exception as exc:
            raise http_error(self.name, exc, url=self.url) from exc

        images = extract_images(data)
        if not images:
            raise ProviderError("opencode: response contained no image data", provider=self.name,
                                detail=str(data)[:300])
        blob, mime = images[0]
        return ImageResult(data=blob, mime=mime, provenance=prov, paid=True,
                           cost_usd=prov["cost_usd"])
