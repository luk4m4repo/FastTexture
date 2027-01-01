"""Mesh replacement at intake + PBR map toggles."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from conftest import small_settings
from fastapi.testclient import TestClient
from PIL import Image

from fasttexture.api.app import create_app
from fasttexture.core.workspace import run_dir
from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.providers.pbr.image_ai import split_pbr_sheet


def _obj() -> bytes:
    return (b"v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\n"
            b"f 1/1 2/2 3/3\n")


def test_replace_mesh_clears_downstream_and_returns_to_intake(workspace: Path):
    client = TestClient(create_app())
    r = client.post("/api/runs", json={
        "demo": True, "demo_sample": "synthetic", "name": "swap",
        "provider": "demo", "auto_approve": True, "views": 6,
    })
    run_id = r.json()["run_id"]
    ctrl = RunController(run_id)
    ctrl.action("next")  # intake -> prepare
    ctrl.action("next")  # prepare geometry
    root = run_dir(run_id)
    assert (root / "geometry" / "mesh_packet.npz").exists()

    r = client.post(f"/api/runs/{run_id}/mesh",
                    files={"file": ("replacement.obj", _obj(), "text/plain")})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "intake"
    assert data["asset"]["mesh_path"].endswith("replacement.obj")
    assert data["asset"]["triangle_count"] == 0
    assert not (root / "geometry").exists()
    doc = ctrl.load()
    assert doc.state.value == "intake"
    assert all(v.status.value == "pending" and not v.generated for v in doc.views)
    # new mesh is valid enough for the next intake/prepare pass
    assert ctrl.action("next")["state"] == "prepare"


def test_replace_mesh_rejects_bad_extension(workspace: Path):
    client = TestClient(create_app())
    run_id = create_run(workspace, name="bad_ext", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, views=6,
                        settings=small_settings())
    r = client.post(f"/api/runs/{run_id}/mesh",
                    files={"file": ("evil.exe", b"MZ", "application/octet-stream")})
    assert r.status_code in {400, 415}


def test_pbr_maps_setting_validation_and_invalidation(workspace: Path):
    run_id = create_run(workspace, name="maps", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, views=6,
                        settings=small_settings())
    ctrl = RunController(run_id)
    doc = ctrl.load()
    assert doc.settings.pbr_maps == ["roughness", "metallic", "normal", "ao"]
    res = ctrl.update_settings({"pbr_maps": ["normal", "roughness", "height"]})
    assert "pbr_maps" in res["changed"]
    assert ctrl.load().settings.pbr_maps == ["roughness", "normal", "height"]
    try:
        ctrl.update_settings({"pbr_maps": ["bogus"]})
    except Exception as exc:  # noqa: BLE001
        assert "unknown PBR map" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected validation error")
    try:
        ctrl.update_settings({"pbr_maps": []})
    except Exception as exc:  # noqa: BLE001
        assert "at least one" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected validation error for empty maps")


def test_split_pbr_sheet_honors_selected_layout():
    # 2 maps -> 2 columns, 1 row: left = roughness, right = normal
    arr = np.zeros((256, 256, 3), np.uint8)
    arr[:, :128] = (90, 90, 90)       # roughness (dark gray)
    arr[:, 128:] = (128, 128, 255)    # normal (blue)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    ch = split_pbr_sheet(buf.getvalue(), ["roughness", "normal"])
    assert set(ch) == {"roughness", "normal"}
    assert 80 <= ch["roughness"].mean() <= 95
    assert ch["normal"][..., 2].mean() > 240
