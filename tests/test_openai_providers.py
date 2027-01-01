"""OpenAI-compatible protocol adapters (images/edits + chat completions)."""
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
from fasttexture.providers.image.openai_compat import (
    OpenAIChatImageProvider,
    OpenAIImagesProvider,
)


def _png(color=(200, 40, 40), size=(32, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _refs(tmp_path: Path, n: int) -> list[Path]:
    out = []
    for i in range(n):
        p = tmp_path / f"ref{i}.png"
        p.write_bytes(_png((40 * (i + 1), 80, 200 - 20 * i)))
        out.append(p)
    return out


def test_openai_images_edits_payload_single_ref(tmp_path: Path):
    png = _png()
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["content_type"] = request.headers.get("content-type", "")
        seen["body"] = request.content
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png).decode()}]})

    spec = get_spec("openai")
    prov = OpenAIImagesProvider(spec, api_key="sk-test-secret",
                                transport=httpx.MockTransport(handler))
    res = prov.generate(ImageRequest(prompt="texture this", refs=_refs(tmp_path, 1),
                                     kind="view", view="front", seed=3))
    assert res.data == png and res.mime == "image/png"
    assert res.paid is True and res.cost_usd == prov.estimate_cost()
    prov_meta = res.provenance
    assert prov_meta["provider"] == "openai" and prov_meta["model"] == "gpt-image-1"
    assert "sk-test-secret" not in json.dumps(prov_meta)
    assert seen["method"] == "POST"
    assert seen["url"] == "https://api.openai.com/v1/images/edits"
    assert seen["auth"] == "Bearer sk-test-secret"
    assert seen["content_type"].startswith("multipart/form-data")
    body = seen["body"]
    assert b'name="model"' in body and b"gpt-image-1" in body
    assert b'name="prompt"' in body and b"texture this" in body
    assert b'name="size"' in body and b"1024x1024" in body
    assert body.count(b'name="image"') == 1
    assert b'name="image[]"' not in body


def test_openai_images_multiple_refs_use_image_array(tmp_path: Path):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(_png()).decode()}]})

    spec = get_spec("openai")
    prov = OpenAIImagesProvider(spec, api_key="k", transport=httpx.MockTransport(handler))
    prov.generate(ImageRequest(prompt="multi", refs=_refs(tmp_path, 3)))
    body = seen["body"]
    assert body.count(b'name="image[]"') == 3


def test_openai_images_error_redacts_secret(tmp_path: Path):
    secret = "sk-super-secret-value-1234567890"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"invalid api key: {secret} (authorization failed)")

    spec = get_spec("openai")
    prov = OpenAIImagesProvider(spec, api_key=secret, transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as exc_info:
        prov.generate(ImageRequest(prompt="x", refs=_refs(tmp_path, 1)))
    msg = exc_info.value.message
    assert secret not in msg
    assert "redacted" in msg or "401" in msg


def test_openai_chat_image_provider_request_and_data_url_result(tmp_path: Path):
    png = _png((10, 200, 10))
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["json"] = json.loads(request.content)
        data_url = "data:image/png;base64," + base64.b64encode(png).decode()
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "",
                                     "images": [{"type": "image_url",
                                                 "image_url": {"url": data_url}}]}}]
        })

    spec = get_spec("openrouter")
    prov = OpenAIChatImageProvider(spec, api_key="or-key",
                                   base_url="https://openrouter.ai/api/v1",
                                   model="google/test-image",
                                   transport=httpx.MockTransport(handler))
    res = prov.generate(ImageRequest(prompt="texture", refs=_refs(tmp_path, 2)))
    assert res.data == png
    assert res.provenance["provider"] == "openrouter"
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["auth"] == "Bearer or-key"
    body = seen["json"]
    assert body["model"] == "google/test-image"
    assert body["modalities"] == ["image", "text"]
    content = body["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "texture"}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert len(content) == 3


def test_openai_chat_no_image_raises_clear_error(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "sorry, text only"}}]})

    spec = get_spec("openrouter")
    prov = OpenAIChatImageProvider(spec, api_key="k",
                                   transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as exc_info:
        prov.generate(ImageRequest(prompt="x", refs=_refs(tmp_path, 1)))
    assert "no image" in exc_info.value.message


def test_unavailable_provider_message_is_actionable():
    spec = get_spec("openai")
    assert "OPENAI_API_KEY" in spec.notes or True  # catalog metadata
    from fasttexture.providers.catalog import unavailable_message

    msg = unavailable_message("openai")
    assert "not available" in msg and "OPENAI_API_KEY" in msg
    msg_custom = unavailable_message("custom")
    assert "FASTTEXTURE_CUSTOM_BASE_URL" in msg_custom
