"""AI image-provider PBR: split a 2x2 map sheet into PBR channels."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image

import fasttexture.providers.registry as registry
from fasttexture.providers.base import ImageResult, PBRRequest
from fasttexture.providers.pbr.image_ai import ImageAiPBR, split_pbr_sheet


def _sheet_png() -> bytes:
    img = Image.new("RGB", (256, 256), (0, 0, 0))
    arr = np.asarray(img).copy()
    arr[0:128, 0:128] = (100, 100, 100)      # roughness
    arr[0:128, 128:256] = (50, 50, 50)       # metallic
    arr[128:256, 0:128] = (200, 200, 200)    # AO
    arr[128:256, 128:256] = (128, 128, 255)  # normal
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


def test_split_pbr_sheet_channels():
    ch = split_pbr_sheet(_sheet_png())
    assert set(ch) == {"roughness", "metallic", "ao", "normal"}
    assert ch["roughness"].ndim == 2 and 90 <= ch["roughness"].mean() <= 100
    assert 45 <= ch["metallic"].mean() <= 50
    assert 195 <= ch["ao"].mean() <= 200
    assert ch["normal"].ndim == 3 and ch["normal"][..., 2].mean() > 240


def test_invalid_normal_is_dropped():
    img = Image.new("RGB", (128, 128), (200, 200, 200))  # not blue-dominant
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    ch = split_pbr_sheet(buf.getvalue())
    assert "normal" not in ch


class _FakeImageProvider:
    paid = True

    def available(self) -> bool:
        return True

    def generate(self, req):
        assert req.kind == "pbr_maps"
        assert req.refs
        return ImageResult(data=_sheet_png(), mime="image/png",
                           provenance={"provider": "opencode", "model": "fake"},
                           paid=True, cost_usd=0.0)


def test_image_pbr_uses_view_provider(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(registry, "get_image_provider", lambda name: _FakeImageProvider())
    src = tmp_path / "view.png"
    Image.new("RGB", (64, 64), (120, 80, 40)).save(src)
    res = ImageAiPBR().generate(PBRRequest(view="front", image_path=src, guide_paths={},
                                          materials=[], meta={"image_provider": "opencode"}))
    assert set(res.channels) == {"roughness", "metallic", "ao", "normal"}
    assert res.paid is True
    assert res.provenance["image_provider"] == "opencode"
