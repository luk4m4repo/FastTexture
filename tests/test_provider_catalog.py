"""Provider catalog, custom OpenAI-compatible settings and API wiring."""
from __future__ import annotations

from pathlib import Path

from conftest import small_settings
from fastapi.testclient import TestClient

from fasttexture.api.app import create_app
from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.providers.catalog import (
    get_spec,
    image_provider_ids,
    provider_available,
)
from fasttexture.providers.registry import get_image_provider, provider_status


def test_catalog_lists_broad_providers_and_aliases():
    ids = image_provider_ids()
    for expected in ("demo", "web_manual", "gemini", "opencode", "openai",
                     "openrouter", "fal", "fal_kontext", "fal_seedream", "custom"):
        assert expected in ids
    assert get_spec("web").id == "web_manual"
    status = provider_status()
    assert status["image"]["web"] is True
    assert status["image"]["web_manual"] is True
    assert status["image"]["openai"] is False
    assert status["env"]["OPENAI_API_KEY"] is False


def test_provider_availability_tracks_env_keys(monkeypatch):
    spec = get_spec("openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert provider_available(spec) is True
    assert provider_status()["image"]["openai"] is True
    prov = get_image_provider("openai")
    assert prov.name == "openai" and prov.available() is True
    monkeypatch.delenv("OPENAI_API_KEY")
    assert provider_available(spec) is False
    # fal image providers share FAL_KEY with PBR
    monkeypatch.setenv("FAL_KEY", "fal-test")
    assert provider_status()["image"]["fal"] is True
    assert provider_status()["image"]["fal_kontext"] is True
    assert provider_status()["image"]["fal_seedream"] is True
    assert provider_status()["pbr"]["fal"] is True
    prov = get_image_provider("fal_kontext")
    assert prov.name == "fal_kontext" and prov.model == "fal-ai/flux-pro/kontext"


def test_custom_provider_requires_key_base_url_and_model(monkeypatch):
    spec = get_spec("custom")
    monkeypatch.setenv("FASTTEXTURE_CUSTOM_API_KEY", "secret")
    assert provider_available(spec) is False
    monkeypatch.setenv("FASTTEXTURE_CUSTOM_BASE_URL", "https://relay.example.com/v1")
    assert provider_available(spec) is False
    monkeypatch.setenv("FASTTEXTURE_CUSTOM_MODEL", "image-model")
    assert provider_available(spec) is True
    monkeypatch.setenv("FASTTEXTURE_CUSTOM_MODE", "openai_chat")
    prov = get_image_provider("custom")
    assert prov.name == "custom" and prov.model == "image-model"
    assert prov.base_url == "https://relay.example.com/v1"


def _client(workspace: Path, tmp_path: Path, monkeypatch) -> TestClient:
    home = tmp_path / "ft_home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("FASTTEXTURE_HOME", str(home))
    monkeypatch.setenv("FASTTEXTURE_ENV_FILE", str(home / ".env"))
    return TestClient(create_app())


def test_catalog_api_and_settings_custom_provider(workspace: Path, tmp_path: Path, monkeypatch):
    client = _client(workspace, tmp_path, monkeypatch)
    r = client.get("/api/providers/catalog")
    assert r.status_code == 200
    data = r.json()
    ids = [p["id"] for p in data["image"]]
    assert "openai" in ids and "custom" in ids and "openrouter" in ids
    openai = next(p for p in data["image"] if p["id"] == "openai")
    assert openai["privacy_note"] and openai["available"] is False
    assert any(f["field"] == "openai_api_key" for f in data["key_fields"])
    assert "secret" not in r.text.lower()

    # save the custom provider configuration
    r = client.put("/api/settings", json={
        "custom_api_key": "custom-secret-value",
        "custom_base_url": "https://relay.example.com/v1/",
        "custom_model": "vendor/image-edit",
        "custom_mode": "openai_chat",
    })
    assert r.status_code == 200, r.text
    assert "custom-secret-value" not in r.text
    cfg = r.json()
    assert cfg["custom_provider"] == {
        "base_url": "https://relay.example.com/v1",
        "model": "vendor/image-edit",
        "mode": "openai_chat",
    }
    assert cfg["keys_configured"]["custom"] is True
    assert "custom" in [p["id"] for p in client.get("/api/providers/catalog").json()["image"]
                        if p["available"]]
    env_text = (tmp_path / "ft_home" / ".env").read_text(encoding="utf-8")
    assert "FASTTEXTURE_CUSTOM_API_KEY=custom-secret-value" in env_text
    assert "FASTTEXTURE_CUSTOM_BASE_URL=https://relay.example.com/v1" in env_text

    # localhost http is allowed for local proxies; bad URLs are rejected
    ok = client.put("/api/settings", json={"custom_base_url": "http://localhost:20128/v1"})
    assert ok.status_code == 200, ok.text
    for bad in ("ftp://example.com/v1", "https://user:pass@example.com/v1",
                "https://example.com/v1?x=1", "http://example.com/v1",
                "http://169.254.169.254/latest", "not-a-url"):
        r = client.put("/api/settings", json={"custom_base_url": bad})
        assert r.status_code == 400, f"{bad} should be rejected"
    r = client.put("/api/settings", json={"custom_mode": "bogus"})
    assert r.status_code == 400
    r = client.put("/api/settings", json={"custom_model": "bad model name\n"})
    assert r.status_code == 400


def test_run_provider_validation_and_switch(workspace: Path):
    run_id = create_run(workspace, name="prov_switch", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, settings=small_settings())
    ctrl = RunController(run_id)
    res = ctrl.update_settings({"provider": "openai"})
    assert "provider" in res["changed"]
    doc = ctrl.load()
    assert doc.settings.provider == "openai"
    assert res["settings"]["provider"] == "openai"
    try:
        ctrl.update_settings({"provider": "not-a-provider"})
    except Exception as exc:  # noqa: BLE001
        assert "unknown image provider" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected provider validation error")
    # API rejects unknown provider on run creation too
    client = TestClient(create_app())
    r = client.post("/api/runs", json={"name": "bad", "mesh_path": "uploads/does-not-exist.obj",
                                       "provider": "nope"})
    assert r.status_code == 400
