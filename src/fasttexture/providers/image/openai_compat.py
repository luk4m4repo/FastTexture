"""OpenAI-compatible image providers (generic protocol adapters).

Two protocols cover a wide range of cloud providers and self-hosted gateways:

- ``OpenAIImagesProvider`` — ``POST {base_url}/images/edits`` multipart
  (model, prompt, size, one or more `image` files). OpenAI, new-api / one-api
  relays, LiteLLM gateways and most "OpenAI-compatible" image edit endpoints.
- ``OpenAIChatImageProvider`` — ``POST {base_url}/chat/completions`` with
  text + image_url parts (data URIs) and image output (OpenRouter style).

Both never log or return credentials; provider errors are sanitized and the
exact API key is redacted even if a relay echoes it back.
"""
from __future__ import annotations

import base64
import json
import mimetypes
from pathlib import Path
from typing import Any

import httpx

from ...core.errors import ProviderError, ValidationError
from ..base import (
    DEFAULT_TIMEOUT,
    ImageProvider,
    ImageRequest,
    ImageResult,
    ProviderCall,
    http_error,
    now_iso,
    refs_digest,
)
from ..catalog import (
    ProviderSpec,
    provider_base_url,
    provider_cost,
    provider_key,
    provider_model,
    unavailable_message,
)
from ..net import (
    image_mime,
    looks_like_image,
    read_ref_bytes,
    safe_download,
    validate_base_url,
)


def _b64_image(text: str) -> tuple[bytes, str] | None:
    """Decode a data URL or raw base64 image payload."""
    raw = str(text or "").strip()
    mime = "image/png"
    if raw.startswith("data:"):
        header, _, data = raw.partition(",")
        if ";base64" not in header:
            return None
        mime = header[5:].split(";")[0] or mime
        raw = data
    if len(raw) < 16:
        return None
    try:
        blob = base64.b64decode(raw, validate=False)
    except Exception:
        return None
    if not looks_like_image(blob):
        return None
    return blob, image_mime(blob, mime)


def _provenance(provider: str, spec: ProviderSpec, model: str, req: ImageRequest,
                base_url: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": model,
        "kind": req.kind,
        "view": req.view,
        "seed": req.seed,
        "ai": True,
        "paid": True,
        "cost_usd": provider_cost(spec),
        "at": now_iso(),
        "refs_sha": refs_digest(list(req.refs)),
        "refs_count": len(req.refs),
        "aspect": req.aspect,
        "image_size": req.image_size,
        "endpoint_host": httpx.URL(base_url).host if base_url else "",
    }


class _OpenAIBase(ImageProvider):
    def __init__(self, spec: ProviderSpec, *, api_key: str | None = None,
                 base_url: str | None = None, model: str | None = None,
                 timeout: float | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.spec = spec
        self.name = spec.id
        self.paid = bool(spec.paid)
        self.api_key = api_key if api_key is not None else provider_key(spec)
        self.base_url = base_url if base_url is not None else provider_base_url(spec)
        self.model = model if model is not None else provider_model(spec)
        self.timeout = float(timeout if timeout is not None
                             else spec.extra.get("timeout", DEFAULT_TIMEOUT))
        self._transport = transport

    def available(self) -> bool:  # pragma: no cover - overridden
        return bool(self.api_key)

    def estimate_cost(self) -> float:
        return provider_cost(self.spec) if self.paid else 0.0

    def _require(self) -> str:
        if not self.api_key or not self.model or not self.base_url:
            raise ProviderError(unavailable_message(self.spec), provider=self.name)
        try:
            return validate_base_url(self.base_url)
        except ValidationError as exc:
            raise ProviderError(f"{self.name}: {exc.message}", provider=self.name) from exc

    def _refs(self, req: ImageRequest) -> list[Path]:
        refs = list(req.refs or [])
        limit = self.spec.max_refs
        if limit and len(refs) > limit:
            refs = refs[:limit]
        return [Path(r) for r in refs]

    def _mime(self, p: Path) -> str:
        return mimetypes.guess_type(p.name)[0] or "image/png"

    def _extract_from_json(self, payload: Any, client: httpx.Client) -> tuple[bytes, str]:
        """Default extractor for {"data":[{"b64_json":...} | {"url":...}]}."""
        candidates: list[Any] = []
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, list):
                candidates.extend(data)
            elif isinstance(data, dict):
                candidates.append(data)
            if "b64_json" in payload or "url" in payload:
                candidates.append(payload)
        for item in candidates:
            if not isinstance(item, dict):
                continue
            b64 = item.get("b64_json") or item.get("b64")
            if isinstance(b64, str):
                got = _b64_image(b64)
                if got:
                    return got
            url = item.get("url")
            if isinstance(url, str) and url:
                if url.startswith("data:"):
                    got = _b64_image(url)
                    if got:
                        return got
                    continue
                blob = safe_download(client, url)
                if looks_like_image(blob):
                    return blob, image_mime(blob)
        raise ProviderError(f"{self.name}: response contained no image data", provider=self.name,
                            detail=json.dumps(payload)[:240] if payload is not None else "")


class OpenAIImagesProvider(_OpenAIBase):
    """POST {base_url}/images/edits (multipart)."""

    def available(self) -> bool:
        return bool(self.api_key) and bool(self.base_url) and bool(self.model)

    def _pick_size(self, req: ImageRequest) -> str:
        size = str(req.image_size or "").strip().lower().replace(" ", "")
        allowed = self.spec.extra.get("sizes")
        if allowed:
            if size in allowed:
                return size
            by_aspect = {"1:1": "1024x1024", "16:9": "1536x1024", "3:2": "1536x1024",
                         "9:16": "1024x1536", "2:3": "1024x1536"}
            mapped = by_aspect.get(str(req.aspect or "").strip())
            if mapped and mapped in allowed:
                return mapped
            return ""
        # generic OpenAI-compatible endpoint: pass WxH when it looks sane
        if size and "x" in size and all(part.isdigit() for part in size.split("x", 1)):
            w, h = size.split("x", 1)
            if 256 <= int(w) <= 4096 and 256 <= int(h) <= 4096:
                return f"{int(w)}x{int(h)}"
        return ""

    def generate(self, req: ImageRequest) -> ImageResult:
        base = self._require()
        refs = self._refs(req)
        if not refs:
            raise ProviderError(
                f"{self.name}: this provider needs at least one reference image (clay guide)",
                provider=self.name,
            )
        url = f"{base}/images/edits"
        data: dict[str, str] = {"model": self.model, "prompt": req.prompt, "n": "1"}
        size = self._pick_size(req)
        if size:
            data["size"] = size
        files: list[tuple[str, tuple[str, bytes, str]]] = []
        for ref in refs:
            mime, blob = read_ref_bytes(ref)
            if not blob:
                raise ProviderError(f"{self.name}: empty reference image {ref.name}",
                                    provider=self.name)
            field_name = "image" if len(refs) == 1 else "image[]"
            files.append((field_name, (ref.name, blob, mime)))
        prov = _provenance(self.name, self.spec, self.model, req, base)
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            with ProviderCall(prov), httpx.Client(timeout=self.timeout, transport=self._transport,
                                                  follow_redirects=False) as client:
                resp = client.post(url, data=data, files=files, headers=headers)
                resp.raise_for_status()
                payload = resp.json()
                blob, mime = self._extract_from_json(payload, client)
        except ProviderError:
            raise
        except Exception as exc:  # httpx errors, JSON errors, ...
            raise http_error(self.name, exc, url=url, secret=self.api_key) from exc
        return ImageResult(data=blob, mime=mime, provenance=prov, paid=True,
                           cost_usd=prov["cost_usd"])


class OpenAIChatImageProvider(_OpenAIBase):
    """POST {base_url}/chat/completions with multimodal image references."""

    def available(self) -> bool:
        return bool(self.api_key) and bool(self.base_url) and bool(self.model)

    def generate(self, req: ImageRequest) -> ImageResult:
        base = self._require()
        url = f"{base}/chat/completions"
        parts: list[dict[str, Any]] = [{"type": "text", "text": req.prompt}]
        for ref in self._refs(req):
            mime, blob = read_ref_bytes(ref)
            uri = f"data:{mime};base64,{base64.b64encode(blob).decode('ascii')}"
            parts.append({"type": "image_url", "image_url": {"url": uri}})
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": parts}],
        }
        if self.spec.extra.get("modalities", True):
            body["modalities"] = ["image", "text"]
        headers = {"Authorization": f"Bearer {self.api_key}"}
        headers.update(self.spec.extra.get("headers") or {})
        prov = _provenance(self.name, self.spec, self.model, req, base)
        try:
            with ProviderCall(prov), httpx.Client(timeout=self.timeout, transport=self._transport,
                                                  follow_redirects=False) as client:
                resp = client.post(url, json=body, headers=headers)
                resp.raise_for_status()
                payload = resp.json()
                blob, mime = self._extract_chat_image(payload, client)
        except ProviderError:
            raise
        except Exception as exc:
            raise http_error(self.name, exc, url=url, secret=self.api_key) from exc
        return ImageResult(data=blob, mime=mime, provenance=prov, paid=True,
                           cost_usd=prov["cost_usd"])

    def _extract_chat_image(self, payload: Any, client: httpx.Client) -> tuple[bytes, str]:
        message: Any = None
        if isinstance(payload, dict):
            choices = payload.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                message = choices[0].get("message")
        if message is None:
            raise ProviderError(f"{self.name}: response contained no message",
                                provider=self.name,
                                detail=json.dumps(payload)[:240] if payload is not None else "")
        refs: list[str] = []
        _collect_image_refs(message, refs)
        for ref in refs:
            if ref.startswith("data:"):
                got = _b64_image(ref)
                if got:
                    return got
                continue
            if ref.startswith("https://"):
                try:
                    blob = safe_download(client, ref)
                except ProviderError:
                    continue
                if looks_like_image(blob):
                    return blob, image_mime(blob)
                continue
            got = _b64_image(ref)
            if got:
                return got
        raise ProviderError(
            f"{self.name}: response contained no image (does model {self.model!r} return images and "
            "accept input images via chat completions?)",
            provider=self.name,
            detail=json.dumps(payload)[:200] if payload is not None else "",
        )


def _collect_image_refs(node: Any, out: list[str]) -> None:
    """Walk a chat response message for image URLs / data URLs / b64 fields."""
    if isinstance(node, dict):
        iu = node.get("image_url")
        if isinstance(iu, str):
            out.append(iu)
        elif isinstance(iu, dict) and isinstance(iu.get("url"), str):
            out.append(iu["url"])
        for key in ("b64_json", "b64"):
            val = node.get(key)
            if isinstance(val, str) and val:
                got = _b64_image(val)
                if got:
                    out.append("data:" + got[1] + ";base64," + base64.b64encode(got[0]).decode("ascii"))
        data = node.get("data")
        mime = node.get("mime_type") or node.get("mimeType")
        if isinstance(data, str) and isinstance(mime, str) and mime.startswith("image/"):
            out.append(f"data:{mime};base64,{data}")
        for key, val in node.items():
            if key in {"image_url", "b64_json", "b64"}:
                continue
            _collect_image_refs(val, out)
    elif isinstance(node, list):
        for item in node:
            _collect_image_refs(item, out)
    elif isinstance(node, str):
        s = node.strip()
        if s.startswith("data:image/") and ";base64," in s:
            out.append(s)
