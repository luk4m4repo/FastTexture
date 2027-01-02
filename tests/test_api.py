"""API smoke test: the documented endpoint surface works end to end."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fasttexture.api.app import create_app


@pytest.fixture()
def client(workspace: Path):
    return TestClient(create_app())


def test_api_smoke(client: TestClient):
    # ---- health / providers ------------------------------------------- #
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    r = client.get("/api/providers/status")
    assert r.status_code == 200
    assert r.json()["image"]["demo"] is True

    # ---- runs list is empty -------------------------------------------- #
    assert client.get("/api/runs").json() == []

    # ---- create a demo run --------------------------------------------- #
    r = client.post("/api/runs", json={"demo": True, "name": "smoke",
                                       "provider": "demo", "auto_approve": True,
                                       "views": 6})
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    assert r.json()["state"] == "intake"
    assert r.json()["next_action"]

    # ---- run document with graph nodes ---------------------------------- #
    r = client.get(f"/api/runs/{run_id}")
    assert r.status_code == 200
    doc = r.json()
    assert doc["schema_version"] == 1
    assert len(doc["nodes"]) == 15
    node = doc["nodes"][0]
    for key in ("id", "label", "type", "status", "inputs", "outputs",
                "params", "artifacts", "error", "provider", "cost"):
        assert key in node, f"node missing {key}"
    assert "run_md" in doc

    # ---- art direction --------------------------------------------------- #
    r = client.put(f"/api/runs/{run_id}/art_direction",
                   json={"text": "# Smoke\nmatte orange shell\n"})
    assert r.status_code == 200
    assert "stale_nodes" in r.json()

    # ---- settings -------------------------------------------------------- #
    r = client.post(f"/api/runs/{run_id}/settings",
                    json={"seed": 7, "bake": {"atlas_size": 256}})
    assert r.status_code == 200
    body = r.json()
    assert body["settings"]["seed"] == 7
    assert body["settings"]["bake"]["atlas_size"] == 256

    # ---- advance the pipeline via actions -------------------------------- #
    for _ in range(3):
        r = client.post(f"/api/runs/{run_id}/action", json={"action": "next"})
        assert r.status_code == 200, r.text
        assert r.json()["message"]

    # SSE stream returns events
    got_data = False
    with client.stream("GET", f"/api/runs/{run_id}/events?after=0") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:].strip())
                assert "type" in ev and "ts" in ev
                got_data = True
                break
    assert got_data, "SSE endpoint produced no events"

    # ---- web jobs (empty for demo provider) ------------------------------ #
    r = client.get(f"/api/runs/{run_id}/web_jobs")
    assert r.status_code == 200
    assert r.json()["jobs"] == []
    assert r.json()["paid_calls_possible"] is False

    # ---- artifact serving ------------------------------------------------- #
    r = client.get(f"/api/artifacts/{run_id}/view_packets/clay_turnaround.png")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/png")
    # artifacts are mutable (bakes/GLBs overwritten in place) -> never cache
    assert "no-store" in r.headers.get("cache-control", "")

    # ---- share before it's ready â†’ 409 with guidance ---------------------- #
    r = client.get(f"/api/runs/{run_id}/share")
    assert r.status_code == 409
    assert r.json()["detail"]

    # ---- runs list now has one -------------------------------------------- #
    runs = client.get("/api/runs").json()
    assert len(runs) == 1
    assert runs[0]["run_id"] == run_id
    assert "budget" in runs[0]

    # ---- unknown run â†’ 404 ------------------------------------------------- #
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/artifacts/nope/x.png").status_code == 404


def test_api_upload_and_create_with_paths(client: TestClient, workspace: Path):
    # build the sample mesh through the package itself
    from fasttexture.demo.sample import build_sample_assets

    mesh_rel, refs = build_sample_assets(workspace)

    r = client.post("/api/runs", json={
        "name": "uploaded_run",
        "mesh_path": mesh_rel,
        "reference_paths": refs,
        "provider": "demo",
        "auto_approve": True,
        "views": 6,
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]

    # references were copied into the run folder
    r = client.get(f"/api/runs/{run_id}")
    doc = r.json()
    assert len(doc["refs"]) == 2
    for ref in doc["refs"]:
        assert not Path(ref).is_absolute()
        assert client.get(f"/api/artifacts/{run_id}/{ref}").status_code == 200


def test_api_web_alias_and_ui_serialization(client: TestClient, workspace: Path):
    """The UI contract uses id/status/web aliases and relative atlas paths."""
    from fasttexture.demo.sample import build_sample_assets

    providers = client.get("/api/providers/status").json()
    assert providers["image"]["web"] is True
    assert providers["image"]["web_manual"] is True

    mesh_rel, refs = build_sample_assets(workspace, name="webapi")
    r = client.post("/api/runs", json={
        "name": "webapi", "mesh_path": mesh_rel, "reference_paths": refs,
        "provider": "web", "auto_approve": False, "views": 6,
    })
    assert r.status_code == 200, r.text
    created = r.json()
    run_id = created["id"]
    assert run_id == created["run_id"]
    assert created["status"] == created["state"] == "intake"

    doc = client.get(f"/api/runs/{run_id}").json()
    assert doc["id"] == run_id and doc["status"] == "intake"
    assert "art_direction" in doc and "bake_versions" in doc
    assert doc["art_direction"]
    assert doc["provider"] == "web_manual"

    for _ in range(4):
        r = client.post(f"/api/runs/{run_id}/action", json={"action": "next"})
        assert r.status_code == 200, r.text
    jobs = client.get(f"/api/runs/{run_id}/web_jobs").json()
    assert jobs["paid_calls_possible"] is False
    assert jobs["jobs"] and jobs["jobs"][0]["kind"] == "style_sheet"
    assert jobs["jobs"][0]["prompt_preview"]


def test_app_settings_blender_and_write_only_keys(client: TestClient, workspace: Path,
                                                  tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.delenv("FASTTEXTURE_BLENDER", raising=False)
    monkeypatch.delenv("FASTTEXTURE_ENV_FILE", raising=False)
    monkeypatch.setenv("FASTTEXTURE_WORKSPACE", str(workspace))
    home = tmp_path / "ft_home"
    home.mkdir()
    monkeypatch.setenv("FASTTEXTURE_HOME", str(home))

    r = client.get("/api/settings")
    assert r.status_code == 200
    initial = r.json()
    assert Path(initial["env_file"]) == home.resolve() / ".env"
    assert initial["restart_supported"] is False

    fake_blender = tmp_path / "blender.exe"
    fake_blender.write_text("fake", encoding="utf-8")
    body = {
        "blender_path": str(fake_blender),
        "opencode_api_key": "unit_test_fake_opencode_value",
    }
    r = client.put("/api/settings", json=body)
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["blender_path"] == str(fake_blender.resolve())
    assert updated["blender_available"] is True
    assert updated["keys_configured"]["opencode"] is True
    # write-only: credential value never returned in API or stored in status
    assert "unit_test_fake_opencode_value" not in r.text
    env_text = (home / ".env").read_text(encoding="utf-8")
    assert "OPENCODE_API_KEY=unit_test_fake_opencode_value" in env_text
    assert "FASTTEXTURE_BLENDER=" in env_text
    assert client.get("/api/providers/status").json()["image"]["opencode"] is True

    # blank API key leaves the existing key untouched
    r = client.put("/api/settings", json={"opencode_api_key": ""})
    assert r.status_code == 200
    assert "OPENCODE_API_KEY=unit_test_fake_opencode_value" in (home / ".env").read_text(encoding="utf-8")

    # bad Blender path is rejected without clobbering settings
    r = client.put("/api/settings", json={"blender_path": str(tmp_path / "missing.exe")})
    assert r.status_code == 400
    assert r.json()["detail"]
    assert client.get("/api/settings").json()["blender_available"] is True

    # restart endpoint is unavailable through an unmanaged TestClient
    r = client.post("/api/admin/restart")
    assert r.status_code == 409

