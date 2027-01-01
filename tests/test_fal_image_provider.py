"""fal.ai image-edit provider adapter (queue API, mocked transport)."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from fasttexture.core.errors import ProviderError
from fasttexture.providers.base import ImageRequest
from fasttexture.providers.catalog import get_spec
from fasttexture.providers.image.fal_image import FalImageProvider


def _png(color=(120, 30, 200), size=(24, 24)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _refs(tmp_path: Path, n: int) -> list[Path]:
    out = []
    for i in range(n):
        p = tmp_path / f"r{i}.png"
        p.write_bytes(_png((50 * (i + 1), 60, 180)))
        out.append(p)
    return out


def _router(seen: dict, png: bytes):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST" and url.startswith("https://queue.fal.run/"):
            seen["submit_url"] = url
            seen["auth"] = request.headers.get("authorization")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={
                "request_id": "req-1",
                "status_url": "https://queue.fal.run/req/req-1/status",
                "response_url": "https://queue.fal.run/req/req-1",
            })
        if url.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        if url == "https://queue.fal.run/req/req-1":
            data_url = "data:image/png;base64," + base64.b64encode(png).decode()
            return httpx.Response(200, json={"images": [{"url": data_url}]})
        return httpx.Response(404, text="not found")

    return handler


def test_fal_nano_banana_multi_ref_uses_image_urls(tmp_path: Path):
    png = _png()
    seen: dict = {}
    prov = FalImageProvider(
        get_spec("fal"), api_key="fal-key",
        transport=httpx.MockTransport(_router(seen, png)), sleep=lambda _s: None,
    )
    res = prov.generate(ImageRequest(prompt="texture view", refs=_refs(tmp_path, 2),
                                     kind="view", view="front"))
    assert res.data == png and res.mime == "image/png"
    assert res.paid is True
    assert res.provenance["provider"] == "fal" and res.provenance["request_id"] == "req-1"
    assert seen["submit_url"] == "https://queue.fal.run/fal-ai/nano-banana/edit"
    assert seen["auth"] == "Key fal-key"
    body = seen["body"]
    assert body["prompt"] == "texture view"
    assert isinstance(body["image_urls"], list) and len(body["image_urls"]) == 2
    assert all(u.startswith("data:image/png;base64,") for u in body["image_urls"])
    assert "image_url" not in body


def test_fal_kontext_single_ref_field_and_trim(tmp_path: Path):
    png = _png()
    seen: dict = {}
    prov = FalImageProvider(
        get_spec("fal_kontext"), api_key="fal-key",
        transport=httpx.MockTransport(_router(seen, png)), sleep=lambda _s: None,
    )
    # model takes one reference; adapter defensively trims to max_refs=1
    prov.generate(ImageRequest(prompt="edit", refs=_refs(tmp_path, 3)))
    body = seen["body"]
    assert seen["submit_url"] == "https://queue.fal.run/fal-ai/flux-pro/kontext"
    assert isinstance(body["image_url"], str) and body["image_url"].startswith("data:image/png;base64,")
    assert "image_urls" not in body


def test_fal_failed_job_redacts_secret(tmp_path: Path):
    fake_echo = "fal-unit-fake-000000000000"
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST":
            return httpx.Response(200, json={
                "request_id": "r2",
                "status_url": "https://queue.fal.run/req/r2/status",
                "response_url": "https://queue.fal.run/req/r2",
            })
        calls["n"] += 1
        if url.endswith("/status"):
            return httpx.Response(200, json={"status": "FAILED", "error": f"bad credential {fake_echo}"})
        return httpx.Response(404)

    prov = FalImageProvider(get_spec("fal"), api_key=fake_echo,
                            transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    with pytest.raises(ProviderError) as exc_info:
        prov.generate(ImageRequest(prompt="x", refs=_refs(tmp_path, 1)))
    assert fake_echo not in exc_info.value.message
    assert "failed" in exc_info.value.message.lower()


def test_fal_requires_key_and_refs(tmp_path: Path):
    prov = FalImageProvider(get_spec("fal"), api_key="", transport=httpx.MockTransport(
        lambda r: httpx.Response(500)))
    assert prov.available() is False
    with pytest.raises(ProviderError) as exc_info:
        prov.generate(ImageRequest(prompt="x"))
    assert "FAL_KEY" in exc_info.value.message
