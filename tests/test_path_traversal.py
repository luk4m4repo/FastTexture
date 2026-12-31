"""API security: path traversal, upload limits, mutation token, jail."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fasttexture.api.app import create_app


@pytest.fixture()
def client(workspace: Path):
    return TestClient(create_app())


def _demo_run(client: TestClient) -> str:
    r = client.post("/api/runs", json={"demo": True, "name": "sec",
                                       "provider": "demo", "auto_approve": True,
                                       "views": 6})
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def test_artifact_traversal_is_blocked(client: TestClient, workspace: Path):
    run_id = _demo_run(client)
    # sanity: a real artifact is served
    ok = client.get(f"/api/artifacts/{run_id}/RUN.md")
    assert ok.status_code == 200

    # encoded traversal attempts → 404 (never a file outside the run)
    for evil in (
        f"/api/artifacts/{run_id}/..%2F..%2F..%2F..%2Fetc%2Fpasswd",
        f"/api/artifacts/{run_id}/%2e%2e%2f%2e%2e%2fsecret.txt",
        f"/api/artifacts/{run_id}/..%5C..%5Cwindows%5Csystem32%5Cconfig",
        "/api/artifacts/%2e%2e%2f%2e%2e/secret.txt",
    ):
        resp = client.get(evil)
        assert resp.status_code == 404, f"{evil} -> {resp.status_code}"

    # a path that resolves outside the run folder is rejected too
    resp = client.get(f"/api/artifacts/{run_id}/inputs/../../other_run/RUN.md")
    assert resp.status_code == 404


def test_absolute_and_traversal_mesh_paths_rejected(client: TestClient, workspace: Path):
    for evil_mesh in ("C:\\Windows\\evil.obj", "/etc/passwd",
                      "..\\..\\outside.obj", "../outside.obj"):
        r = client.post("/api/runs", json={"name": "x", "mesh_path": evil_mesh,
                                           "provider": "demo"})
        assert r.status_code == 400, f"{evil_mesh} accepted!"
    # references must be workspace-relative too
    r = client.post("/api/runs", json={"name": "x", "mesh_path": "samples/demo_mesh.obj",
                                       "reference_paths": ["C:\\secrets\\ref.png"],
                                       "provider": "demo"})
    assert r.status_code == 400


def test_upload_type_and_size_limits(client: TestClient, workspace: Path,
                                     monkeypatch: pytest.MonkeyPatch):
    # wrong type → 415
    r = client.post("/api/uploads",
                    files=[("files", ("evil.exe", b"MZ", "application/octet-stream"))])
    assert r.status_code == 415

    # oversized → 413 (limit patched down for the test)
    monkeypatch.setattr("fasttexture.api.app.MAX_UPLOAD_BYTES", 1024)
    big = b"x" * 4096
    r = client.post("/api/uploads", files=[("files", ("big.png", big, "image/png"))])
    assert r.status_code == 413

    # a normal upload succeeds and is workspace-relative
    r = client.post("/api/uploads",
                    files=[("files", ("ref image.png", b"\x89PNG\r\n\x1a\nfake",
                                      "image/png"))])
    assert r.status_code == 200, r.text
    saved = r.json()["files"][0]
    assert not Path(saved["path"]).is_absolute()
    assert (workspace / saved["path"]).exists()


def test_mutation_token_required_when_configured(client: TestClient, workspace: Path,
                                                 monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FASTTEXTURE_API_TOKEN", "sekret-token-1")
    # reads stay open
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/runs").status_code == 200
    # mutations without/with wrong token → 401
    assert client.post("/api/runs", json={"demo": True}).status_code == 401
    r = client.post("/api/runs", json={"demo": True},
                    headers={"X-FastTexture-Token": "wrong"})
    assert r.status_code == 401
    # correct token works
    r = client.post("/api/runs", json={"demo": True, "name": "tok"},
                    headers={"X-FastTexture-Token": "sekret-token-1"})
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    # action endpoint is protected as well
    assert client.post(f"/api/runs/{run_id}/action",
                       json={"action": "next"}).status_code == 401
    r = client.post(f"/api/runs/{run_id}/action", json={"action": "next"},
                    headers={"Authorization": "Bearer sekret-token-1"})
    assert r.status_code == 200, r.text


def test_unknown_actions_rejected(client: TestClient):
    run_id = _demo_run(client)
    # unknown action → rejected by the allowlist (409)
    r = client.post(f"/api/runs/{run_id}/action", json={"action": "rm_rf"})
    assert r.status_code == 409
    # disallowed action for the current state → 409
    r = client.post(f"/api/runs/{run_id}/action", json={"action": "share"})
    assert r.status_code == 409


def test_providers_status_has_no_secrets(client: TestClient):
    r = client.get("/api/providers/status")
    assert r.status_code == 200
    text = r.text
    body = r.json()
    assert body["image"]["demo"] is True
    assert body["image"]["web_manual"] is True
    assert body["image"]["gemini"] is False      # no key in test env
    # booleans only — nothing key-shaped ever serialized
    for value in _walk_values(body):
        assert isinstance(value, (bool, int, str)), f"non-boolean leaf: {value!r}"
    assert "AIza" not in text and "sk-" not in text


def _walk_values(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from _walk_values(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_values(v)
    else:
        yield node
