"""Hosted PBR via the FAL queue API (``FAL_KEY``) — image-to-PBR maps.

Submit → poll → result.  Input images are sent as data URIs (with an
upload fallback for large payloads); result images may be URLs or data
URIs.  Any failure raises :class:`ProviderError` — the pipeline then fills
missing channels from the deterministic derived fallback with a warning.
"""
from __future__ import annotations

import base64
import io
import os
import time
from typing import Any

import httpx

from ...core.errors import ProviderError
from ..base import DEFAULT_TIMEOUT, PBRProvider, PBRRequest, PBRResult, ProviderCall, now_iso

ENV_KEY = "FAL_KEY"
ENV_MODEL = "FASTTEXTURE_FAL_MODEL"
QUEUE_BASE = os.environ.get("FASTTEXTURE_FAL_QUEUE_BASE", "https://queue.fal.run").rstrip("/")
DEFAULT_MODEL = os.environ.get(ENV_MODEL, "fal-ai/patina")
UPLOAD_URL = os.environ.get("FASTTEXTURE_FAL_UPLOAD_URL", "https://rest.alpha.fal.ai/upload")
POLL_INTERVAL = 1.5
POLL_TIMEOUT = 120.0
DATA_URI_LIMIT = 6_000_000  # bytes of base64 before switching to upload

# response key / map_type aliases → channel names
_ALIASES: dict[str, tuple[str, ...]] = {
    "basecolor": ("base_color", "basecolor", "albedo", "diffuse", "color", "image"),
    "roughness": ("roughness", "rough"),
    "metallic": ("metallic", "metal", "metalness"),
    "normal": ("normal", "normal_map", "normals"),
    "ao": ("ao", "ambient_occlusion", "occlusion"),
    "height": ("height", "displacement", "depth"),
    "uncertainty": ("uncertainty", "confidence"),
}


def _data_uri(path: str) -> str:
    import mimetypes

    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    with open(path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    return f"data:{mime};base64,{b64}"


class FalPatinaPBR(PBRProvider):
    name = "fal"
    paid = True

    def __init__(self, *, api_key: str | None = None, model: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT, transport: httpx.BaseTransport | None = None,
                 sleep=time.sleep) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get(ENV_KEY, "")
        self.model = model or DEFAULT_MODEL
        self.timeout = timeout
        self._transport = transport
        self._sleep = sleep

    def available(self) -> bool:
        return bool(self.api_key)

    # ------------------------------------------------------------------ #
    def generate(self, req: PBRRequest) -> PBRResult:
        if not self.available():
            raise ProviderError("fal: no FAL_KEY configured", provider=self.name)
        headers = {"Authorization": f"Key {self.api_key}"}
        prov: dict[str, Any] = {
            "provider": self.name, "model": self.model, "seed": req.seed,
            "view": req.view, "ai": True, "paid": True, "cost_usd": 0.0,
            "at": now_iso(),
        }
        try:
            with ProviderCall(prov), httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                image_ref = self._input_image(client, str(req.image_path))
                body: dict[str, Any] = {"image_url": image_ref}
                selected = req.meta.get("pbr_maps")
                if selected:
                    fal_names = {"roughness": "roughness", "metallic": "metalness",
                                 "normal": "normal", "height": "height",
                                 "basecolor": "basecolor"}
                    maps = [fal_names[m] for m in selected if m in fal_names]
                    if not maps:
                        raise ProviderError(
                            "fal PATINA does not generate the selected map(s) "
                            f"({', '.join(str(m) for m in selected)}); supported: "
                            "roughness, metallic, normal, height",
                            provider=self.name,
                        )
                    body["maps"] = maps
                if req.seed:
                    body["seed"] = int(req.seed)
                submit = client.post(f"{QUEUE_BASE}/{self.model}", json=body, headers=headers)
                submit.raise_for_status()
                job = submit.json()
                payload = self._await_result(client, job, headers)
        except ProviderError:
            raise
        except Exception as exc:
            from ..base import http_error

            raise http_error(self.name, exc) from exc

        channels = self._download_channels(client, payload)
        if not channels:
            raise ProviderError("fal: result contained no usable images", provider=self.name,
                                detail=str(payload)[:300])
        prov["request_id"] = str(job.get("request_id", ""))
        prov["channels"] = {k: "pbr_cloud" for k in channels}
        # fal-ai/patina pricing: $0.01 base + $0.01 per megapixel per map.
        first = next(iter(channels.values()))
        megapixels = (first.shape[0] * first.shape[1]) / 1_000_000.0 if first.ndim >= 2 else 1.0
        cost = round(0.01 + 0.01 * megapixels * len(channels), 4)
        prov["cost_usd"] = cost
        prov["price_note"] = "estimated: $0.01 + $0.01/MP/output map (fal-ai/patina)"
        return PBRResult(channels=channels, provenance=prov, paid=True, cost_usd=cost)

    # ------------------------------------------------------------------ #
    def _input_image(self, client: httpx.Client, path: str) -> str:
        uri = _data_uri(path)
        if len(uri) <= DATA_URI_LIMIT:
            return uri
        # large payload: use the official upload endpoint
        with open(path, "rb") as fh:
            up = client.post(
                UPLOAD_URL,
                files={"file": (os.path.basename(path), fh, "image/png")},
                headers={"Authorization": f"Key {self.api_key}"},
            )
        up.raise_for_status()
        data = up.json()
        url = data.get("url") if isinstance(data, dict) else None
        if not url:
            raise ProviderError("fal: upload returned no url", provider=self.name)
        return str(url)

    def _await_result(self, client: httpx.Client, job: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        status_url = job.get("status_url")
        response_url = job.get("response_url")
        if not status_url or not response_url:
            # some endpoints return the result directly
            if isinstance(job, dict) and ("images" in job or "url" in job):
                return job
            raise ProviderError("fal: submit response missing status/response urls",
                                provider=self.name, detail=str(job)[:200])
        deadline = time.monotonic() + POLL_TIMEOUT
        while time.monotonic() < deadline:
            st = client.get(str(status_url), headers=headers)
            st.raise_for_status()
            state = st.json()
            status = str(state.get("status", "")).upper()
            if status in {"COMPLETED", "SUCCEEDED"}:
                res = client.get(str(response_url), headers=headers)
                res.raise_for_status()
                return res.json()
            if status in {"FAILED", "ERROR", "CANCELLED"}:
                raise ProviderError(f"fal: job {status.lower()} — {str(state.get('error',''))[:200]}",
                                    provider=self.name, retryable=False)
            self._sleep(POLL_INTERVAL)
        raise ProviderError("fal: timed out waiting for result", provider=self.name, retryable=True)

    # ------------------------------------------------------------------ #
    def _download_channels(self, client: httpx.Client, payload: Any) -> dict[str, Any]:
        import numpy as np
        from PIL import Image

        found: dict[str, Any] = {}

        def handle_image(key: str, node: Any) -> None:
            blob = _image_bytes(node, client)
            if blob is None:
                return
            try:
                arr = np.asarray(Image.open(io.BytesIO(blob)).convert("RGB"))
            except Exception:
                return
            found.setdefault(key, arr)

        # Real fal-ai/patina response:
        #   {"images": [{"url": "...", "map_type": "roughness"}, ...], ...}
        images = payload.get("images") if isinstance(payload, dict) else None
        if isinstance(images, list):
            for item in images:
                if not isinstance(item, dict):
                    continue
                url = item.get("url") or item.get("image_url") or item.get("uri")
                map_type = str(
                    item.get("map_type") or item.get("map") or item.get("type") or ""
                )
                channel = _match_channel(map_type)
                if not channel:
                    # fall back to the file name hint, e.g. "roughness.png"
                    channel = _match_channel(os.path.splitext(str(item.get("file_name", "")))[0])
                if channel and url:
                    handle_image(channel, url)
            if found:
                return found

        def walk(node: Any, key: str = "") -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    lk = str(k).lower()
                    if lk in ("url", "image_url", "uri") and isinstance(v, str):
                        channel = _match_channel(key) or _match_channel(lk) or "basecolor"
                        handle_image(channel, v)
                    else:
                        walk(v, lk)
            elif isinstance(node, list):
                for item in node:
                    walk(item, key)
            elif isinstance(node, str):
                channel = _match_channel(key)
                if channel:
                    handle_image(channel, node)

        walk(payload)
        return found


def _match_channel(key: str) -> str | None:
    key = str(key).lower()
    for channel, aliases in _ALIASES.items():
        if key in aliases:
            return channel
    return None


def _image_bytes(node: Any, client: httpx.Client | None = None) -> bytes | None:
    if not isinstance(node, str):
        return None
    if node.startswith("data:"):
        try:
            b64 = node.split(",", 1)[1]
            return base64.b64decode(b64)
        except (IndexError, ValueError):
            return None
    if node.startswith("http://") or node.startswith("https://"):
        try:
            if client is None:
                with httpx.Client(timeout=DEFAULT_TIMEOUT) as c:
                    r = c.get(node)
                    r.raise_for_status()
                    return r.content
            r = client.get(node)
            r.raise_for_status()
            return r.content
        except Exception:
            return None
    return None
