"""fal.ai queue image-edit provider (FAL_KEY shared with PATINA PBR).

Curated per-model presets live in :mod:`fasttexture.providers.catalog`; this
adapter handles submit → poll → download, data-URI inputs with upload fallback
for large images, and per-model input field names (`image_url` vs
`image_urls`).
"""
from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

from ...core.errors import ProviderError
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
from ..net import image_mime, looks_like_image, safe_download

DATA_URI_LIMIT = 6_000_000
POLL_INTERVAL = 1.5
POLL_TIMEOUT = 180.0


def _data_uri(path: str) -> str:
    import mimetypes

    mime = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    return f"data:{mime};base64,{b64}"


class FalImageProvider(ImageProvider):
    def __init__(self, spec: ProviderSpec, *, api_key: str | None = None,
                 model: str | None = None, queue_base: str | None = None,
                 upload_url: str | None = None, timeout: float | None = None,
                 transport: httpx.BaseTransport | None = None,
                 sleep=time.sleep) -> None:
        self.spec = spec
        self.name = spec.id
        self.paid = bool(spec.paid)
        self.api_key = api_key if api_key is not None else provider_key(spec)
        self.model = model if model is not None else (provider_model(spec) or spec.default_model)
        self.queue_base = (queue_base or os.environ.get("FASTTEXTURE_FAL_QUEUE_BASE")
                           or provider_base_url(spec) or "https://queue.fal.run").rstrip("/")
        self.upload_url = upload_url or os.environ.get(
            "FASTTEXTURE_FAL_UPLOAD_URL", "https://rest.alpha.fal.ai/upload")
        self.timeout = float(timeout if timeout is not None
                             else spec.extra.get("timeout", DEFAULT_TIMEOUT))
        self._transport = transport
        self._sleep = sleep

    def available(self) -> bool:
        return bool(self.api_key)

    def estimate_cost(self) -> float:
        return provider_cost(self.spec) if self.paid else 0.0

    def generate(self, req: ImageRequest) -> ImageResult:
        if not self.api_key:
            raise ProviderError(unavailable_message(self.spec), provider=self.name)
        refs = [Path(r) for r in (req.refs or [])]
        limit = self.spec.max_refs
        if limit and len(refs) > limit:
            refs = refs[:limit]
        if not refs:
            raise ProviderError(
                f"{self.name}: this provider needs at least one reference image (clay guide)",
                provider=self.name,
            )
        headers = {"Authorization": f"Key {self.api_key}"}
        prov: dict[str, Any] = {
            "provider": self.name, "model": self.model, "kind": req.kind, "view": req.view,
            "seed": req.seed, "ai": True, "paid": True, "cost_usd": provider_cost(self.spec),
            "at": now_iso(), "refs_sha": refs_digest(list(req.refs)), "refs_count": len(refs),
            "aspect": req.aspect, "image_size": req.image_size,
        }
        job: dict[str, Any] = {}
        try:
            with ProviderCall(prov), httpx.Client(timeout=self.timeout, transport=self._transport,
                                                  follow_redirects=False) as client:
                urls = [self._input_image(client, headers, str(r)) for r in refs]
                field = str(self.spec.extra.get("image_field") or "image_urls")
                body: dict[str, Any] = {"prompt": req.prompt}
                if self.spec.extra.get("multi", True):
                    body[field] = urls
                else:
                    body[field] = urls[0]
                submit = client.post(f"{self.queue_base}/{self.model.lstrip('/')}",
                                     json=body, headers=headers)
                submit.raise_for_status()
                job = submit.json()
                payload = self._await_result(client, job, headers)
                blob, mime = self._extract_image(client, payload)
        except ProviderError:
            raise
        except Exception as exc:
            raise http_error(self.name, exc, secret=self.api_key) from exc
        prov["request_id"] = str(job.get("request_id", ""))
        return ImageResult(data=blob, mime=mime, provenance=prov, paid=True,
                           cost_usd=prov["cost_usd"])

    # ------------------------------------------------------------------ #
    def _input_image(self, client: httpx.Client, headers: dict[str, str], path: str) -> str:
        uri = _data_uri(path)
        if len(uri) <= DATA_URI_LIMIT:
            return uri
        with open(path, "rb") as fh:
            up = client.post(
                self.upload_url,
                files={"file": (os.path.basename(path), fh, "image/png")},
                headers=headers,
            )
        up.raise_for_status()
        data = up.json()
        url = None
        if isinstance(data, dict):
            url = data.get("url") or data.get("access_url")
        if not url:
            raise ProviderError("fal: upload returned no url", provider=self.name)
        return str(url)

    def _await_result(self, client: httpx.Client, job: Any,
                      headers: dict[str, str]) -> Any:
        if not isinstance(job, dict):
            raise ProviderError("fal: unexpected submit response", provider=self.name)
        status_url = job.get("status_url")
        response_url = job.get("response_url")
        if not status_url or not response_url:
            if "images" in job or "image" in job:
                return job
            raise ProviderError("fal: submit response missing status/response urls",
                                provider=self.name, detail=str(job)[:200])
        deadline = time.monotonic() + POLL_TIMEOUT
        while time.monotonic() < deadline:
            st = client.get(str(status_url), headers=headers)
            st.raise_for_status()
            state = st.json()
            status = str(state.get("status", "")).upper() if isinstance(state, dict) else ""
            if status in {"COMPLETED", "SUCCEEDED"}:
                res = client.get(str(response_url), headers=headers)
                res.raise_for_status()
                return res.json()
            if status in {"FAILED", "ERROR", "CANCELLED"}:
                err = state.get("error", "") if isinstance(state, dict) else ""
                if isinstance(err, (dict, list)):
                    err = json.dumps(err)
                msg = str(err).replace(self.api_key, "[redacted]") if self.api_key else str(err)
                raise ProviderError(f"fal: job {status.lower()} — {msg[:200]}",
                                    provider=self.name, retryable=False)
            self._sleep(POLL_INTERVAL)
        raise ProviderError("fal: timed out waiting for result", provider=self.name, retryable=True)

    def _extract_image(self, client: httpx.Client, payload: Any) -> tuple[bytes, str]:
        refs: list[str] = []
        _collect_fal_refs(payload, refs)
        last_err = ""
        for ref in refs:
            if ref.startswith("data:"):
                header, _, data = ref.partition(",")
                if ";base64" in header:
                    try:
                        blob = base64.b64decode(data, validate=False)
                    except Exception:
                        continue
                    if looks_like_image(blob):
                        return blob, image_mime(blob)
                continue
            if ref.startswith("https://"):
                try:
                    blob = safe_download(client, ref)
                except ProviderError as exc:
                    last_err = exc.message
                    continue
                if looks_like_image(blob):
                    return blob, image_mime(blob)
        raise ProviderError("fal: result contained no usable image", provider=self.name,
                            detail=(last_err or json.dumps(payload))[:240])


def _collect_fal_refs(node: Any, out: list[str]) -> None:
    if isinstance(node, dict):
        for key in ("url", "image_url"):
            val = node.get(key)
            if isinstance(val, str) and val:
                out.append(val)
        for key in ("images", "image", "output", "result"):
            if key in node:
                _collect_fal_refs(node[key], out)
        for key, val in node.items():
            if key in {"url", "image_url", "images", "image", "output", "result"}:
                continue
            if isinstance(val, (dict, list)):
                _collect_fal_refs(val, out)
    elif isinstance(node, list):
        for item in node:
            _collect_fal_refs(item, out)
    elif isinstance(node, str):
        s = node.strip()
        if s.startswith("data:image/") or s.startswith("https://"):
            out.append(s)
