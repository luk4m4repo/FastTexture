"""Run deletion API + bundled Spaceship offline demo sample."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from fasttexture.api.app import create_app
from fasttexture.core.workspace import run_dir


def test_delete_run_removes_folder_and_404s_after(workspace: Path):
    client = TestClient(create_app())
    r = client.post("/api/runs", json={
        "demo": True, "demo_sample": "synthetic", "name": "to_delete",
        "provider": "demo", "auto_approve": True, "views": 6,
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    folder = run_dir(run_id)
    assert folder.is_dir()
    r = client.delete(f"/api/runs/{run_id}")
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] == run_id
    assert not folder.exists()
    assert client.delete(f"/api/runs/{run_id}").status_code == 404
    assert all(x.get("id") != run_id for x in client.get("/api/runs").json())


def test_delete_run_refuses_active_action(workspace: Path):
    from fasttexture.action_runtime import finish_action, start_action

    client = TestClient(create_app())
    r = client.post("/api/runs", json={
        "demo": True, "demo_sample": "synthetic", "name": "busy",
        "provider": "demo", "auto_approve": True, "views": 6,
    })
    run_id = r.json()["run_id"]
    assert start_action(run_id, "next")
    try:
        r = client.delete(f"/api/runs/{run_id}")
        assert r.status_code == 409
        assert run_dir(run_id).is_dir()
    finally:
        finish_action(run_id)


def test_spaceship_demo_sample_is_bundled_and_offline(workspace: Path):
    from conftest import small_settings

    from fasttexture.demo.sample import spaceship_assets_available
    from fasttexture.pipeline.controller import RunController, create_run
    from fasttexture.providers.base import ImageRequest
    from fasttexture.providers.image.demo import DemoImageProvider

    assert spaceship_assets_available()
    run_id = create_run(workspace, name="ship_demo", demo=True, sample="spaceship",
                        provider="demo", auto_approve=True, views=6,
                        settings=small_settings())
    root = run_dir(run_id)
    assert (root / "inputs" / "demo_sample.json").is_file()
    assert (root / "inputs" / "spaceship_demo.obj").stat().st_size > 1_000_000
    assert "starfighter" in (root / "art_direction.md").read_text(encoding="utf-8").lower()

    prov = DemoImageProvider()
    style = prov.generate(ImageRequest(prompt="x", kind="style_sheet",
                                       meta={"run_root": str(root)}))
    assert style.provenance.get("bundled") is True
    assert style.data[:3] == b"\xff\xd8\xff"  # JPEG bundled look sheet
    view = prov.generate(ImageRequest(prompt="x", kind="view", view="front",
                                      meta={"run_root": str(root), "view": "front"}))
    assert view.provenance.get("bundled") is True
    assert view.data[:3] == b"\xff\xd8\xff"
    assert view.paid is False

    # only latest generated images are bundled (no iteration/depth/pbr trees)
    bundle = Path(__import__("fasttexture.demo.sample", fromlist=["SPACESHIP_DIR"]).SPACESHIP_DIR)
    assert sorted(p.name for p in (bundle / "views").glob("*")) == sorted(
        f"{v}.jpg" for v in ["front", "back", "right", "left", "top", "bottom",
                             "front_left", "front_right", "back_left", "back_right"])
    assert not (bundle / "bake").exists() and not (bundle / "pbr").exists()
    # controller can be constructed with the offline demo provider
    ctrl = RunController(run_id)
    assert ctrl.load().asset.mesh_path.endswith(".obj")
