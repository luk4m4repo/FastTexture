"""fal PATINA adapter: parse the real images[].map_type response schema."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from fasttexture.providers.base import PBRRequest
from fasttexture.providers.pbr.fal_patina import FalPatinaPBR


def _png_data_uri(color: tuple[int, int, int]) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (1024, 1024), color).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def test_patina_images_map_type_response_parsing(tmp_path: Path):
    maps = {
        "basecolor": (200, 100, 60),
        "normal": (128, 128, 255),
        "roughness": (180, 180, 180),
        "metalness": (0, 0, 0),
        "height": (90, 90, 90),
    }
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/fal-ai/patina"):
            seen["submit"] = json.loads(request.content)
            return httpx.Response(202, json={
                "request_id": "req-1",
                "status_url": "https://queue.fal.run/req-1/status",
                "response_url": "https://queue.fal.run/req-1",
            })
        if url.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        if url.endswith("/req-1"):
            return httpx.Response(200, json={
                "images": [
                    {"url": _png_data_uri(rgb), "map_type": name, "file_name": f"{name}.png"}
                    for name, rgb in maps.items()
                ],
                "seed": 0,
            })
        return httpx.Response(404)

    provider = FalPatinaPBR(api_key="test-key", transport=httpx.MockTransport(handler),
                            sleep=lambda _s: None)
    img = tmp_path / "in.png"
    Image.new("RGB", (64, 64), (10, 20, 30)).save(img)
    res = provider.generate(PBRRequest(view="front", image_path=img, guide_paths={}, materials=[]))

    assert set(res.channels) == {"basecolor", "normal", "roughness", "metallic", "height"}
    assert res.channels["metallic"].shape[:2] == (1024, 1024)
    # estimate: $0.01 base + 5 * $0.01 per MP (1024x1024 = 1.048576 MP)
    assert res.cost_usd == pytest.approx(0.0624, abs=1e-4)
    assert res.provenance["request_id"] == "req-1"
    assert "image_url" in seen["submit"]
