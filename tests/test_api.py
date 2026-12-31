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
    assert len(doc["nodes"]) == 13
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

    # ---- share before it's ready → 409 with guidance ---------------------- #
    r = client.get(f"/api/runs/{run_id}/share")
    assert r.status_code == 409
    assert r.json()["detail"]

    # ---- runs list now has one -------------------------------------------- #
    runs = client.get("/api/runs").json()
    assert len(runs) == 1
    assert runs[0]["run_id"] == run_id
    assert "budget" in runs[0]

    # ---- unknown run → 404 ------------------------------------------------- #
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
