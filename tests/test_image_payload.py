import base64
import json

import httpx

from fasttexture.providers.base import ImageRequest, build_generate_payload
from fasttexture.providers.image.opencode import OpencodeImageProvider


def test_custom_pixel_size_omits_aspect_ratio():
    req = ImageRequest(prompt="draw", aspect="1:1", image_size="1024x1024")
    cfg = build_generate_payload(req)["generationConfig"]["imageConfig"]
    assert cfg == {"imageSize": "1024x1024"}
    assert "aspectRatio" not in cfg


def test_custom_pixel_size_normalizes_separators():
    req = ImageRequest(prompt="draw", aspect="16:9", image_size="1536 x 864")
    cfg = build_generate_payload(req)["generationConfig"]["imageConfig"]
    assert cfg == {"imageSize": "1536x864"}


def test_resolution_tier_keeps_aspect_ratio():
    req = ImageRequest(prompt="draw", aspect="16:9", image_size="2K")
    cfg = build_generate_payload(req)["generationConfig"]["imageConfig"]
    assert cfg == {"imageSize": "2K", "aspectRatio": "16:9"}


def test_aspect_only_when_size_unset():
    req = ImageRequest(prompt="draw", aspect="1:1", image_size="")
    cfg = build_generate_payload(req)["generationConfig"]["imageConfig"]
    assert cfg == {"aspectRatio": "1:1"}


def test_opencode_request_payload_has_no_aspect_ratio_for_pixels():
    seen = {}
    png = b"\x89PNG\r\n\x1a\nfake"
    body = {
        "candidates": [{
            "content": {"parts": [{
                "inlineData": {"mimeType": "image/png", "data": base64.b64encode(png).decode()}
            }]}
        }]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen["json"] = json.loads(request.content)
        return httpx.Response(200, json=body)

    provider = OpencodeImageProvider(api_key="k", transport=httpx.MockTransport(handler))
    res = provider.generate(ImageRequest(prompt="draw a ship", aspect="1:1", image_size="1024x1024"))
    assert res.data == png
    cfg = seen["json"]["generationConfig"]["imageConfig"]
    assert cfg == {"imageSize": "1024x1024"}
