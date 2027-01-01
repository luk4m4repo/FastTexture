"""Selectable camera plan: recommended vs optional views, validation, invalidation."""
from __future__ import annotations

import json
from pathlib import Path

from conftest import small_settings
from fastapi.testclient import TestClient

from fasttexture.api.app import create_app
from fasttexture.core.errors import ValidationError
from fasttexture.core.workspace import run_dir
from fasttexture.geometry.cameras import (
    ALL_VIEWS,
    MIN_VIEWS,
    OPTIONAL_VIEWS,
    RECOMMENDED_VIEWS,
    camera_set,
    normalize_views,
)
from fasttexture.geometry.mesh import Mesh
from fasttexture.pipeline.controller import RunController, create_run


def test_catalog_tiers_and_normalization():
    assert RECOMMENDED_VIEWS == ["front", "back", "right", "left", "top", "bottom"]
    assert OPTIONAL_VIEWS == ["front_left", "front_right", "back_left", "back_right"]
    assert ALL_VIEWS == RECOMMENDED_VIEWS + OPTIONAL_VIEWS
    # canonical catalog order regardless of input order, duplicates removed
    assert normalize_views(["top", "Front", "front", "left"]) == ["front", "left", "top"]
    try:
        normalize_views(["front", "back"])
    except ValidationError as exc:
        assert f"at least {MIN_VIEWS}" in exc.message
    else:  # pragma: no cover
        raise AssertionError("expected min-view validation error")
    try:
        normalize_views(["front", "back", "left", "sideways"])
    except ValidationError as exc:
        assert "unknown view" in exc.message
    else:  # pragma: no cover
        raise AssertionError("expected unknown-view validation error")


def test_camera_set_honors_custom_names_with_shared_scale():
    mesh = Mesh(
        positions=[(0, 0, 0), (2, 0, 0), (0, 1, 0), (0, 0, 3)],
        texcoords=[(0, 0), (1, 0), (0, 1), (1, 1)],
        normals=[],
        faces=[(0, 1, 2), (0, 1, 3)],
        face_material=[0, 0],
        materials=["default"],
        source="unit",
    )
    mesh.finalize()
    cams = camera_set(mesh, names=["top", "front_left", "back"])
    assert [c["name"] for c in cams] == ["back", "top", "front_left"]
    assert len({c["ortho_half"] for c in cams}) == 1


def test_create_run_with_custom_view_selection_generates_only_those_views(
    workspace: Path, counting_demo
):
    run_id = create_run(
        workspace, name="custom_views", demo=True, sample="synthetic",
        provider="demo", auto_approve=True,
        view_names=["front", "back", "top"],
        settings=small_settings(),
    )
    ctrl = RunController(run_id, image_provider=counting_demo)
    doc = ctrl.load()
    assert doc.settings.view_names == ["front", "back", "top"]
    assert doc.settings.views == 3
    assert [v.name for v in doc.views] == ["front", "back", "top"]

    for _ in range(12):
        doc = ctrl.load()
        if doc.state.value in {"pbr", "pbr_review", "done", "failed"}:
            break
        ctrl.action("next")
    doc = ctrl.load()
    assert doc.state.value in {"pbr", "pbr_review", "done"}, doc.errors
    cams = json.loads(
        (run_dir(run_id) / "geometry" / "cameras.json").read_text(encoding="utf-8"))["cameras"]
    assert [c["name"] for c in cams] == ["front", "back", "top"]
    # 1 style sheet + 3 view images only (no calls for unselected views)
    view_calls = [c for c in counting_demo.calls if ":view:" in c]
    assert len(view_calls) == 3
    assert len([c for c in counting_demo.calls if ":style_sheet:" in c]) == 1
    for n in ("left", "right", "bottom", "front_left"):
        assert not any(c.endswith(f":{n}") for c in counting_demo.calls)


def test_update_settings_view_selection_validates_and_resets(workspace: Path):
    run_id = create_run(
        workspace, name="views_settings", demo=True, sample="synthetic",
        provider="demo", auto_approve=True, settings=small_settings(),
    )
    ctrl = RunController(run_id)
    # before geometry: just updates the plan
    res = ctrl.update_settings({"view_names": ["top", "front", "back", "left"]})
    assert "view_names" in res["changed"]
    doc = ctrl.load()
    assert doc.settings.view_names == ["front", "back", "left", "top"]
    assert doc.settings.views == 4
    assert [v.name for v in doc.views] == ["front", "back", "left", "top"]
    assert doc.state.value == "intake"

    for bad in (["front", "back"], ["front", "back", "diagonal"], []):
        try:
            ctrl.update_settings({"view_names": bad})
        except ValidationError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"expected validation error for {bad}")

    # prepare geometry (free)
    ctrl.action("next")
    ctrl.action("next")
    doc = ctrl.load()
    assert doc.state.value == "style_draft"
    root = run_dir(run_id)
    assert (root / "geometry" / "cameras.json").exists()

    # changing selection after prep clears geometry + downstream and returns to intake
    res = ctrl.update_settings({"view_names": ["front", "back", "top"]})
    assert "view_names" in res["changed"]
    doc = ctrl.load()
    assert doc.state.value == "intake"
    assert doc.settings.view_names == ["front", "back", "top"]
    assert doc.settings.views == 3
    assert [v.name for v in doc.views] == ["front", "back", "top"]
    assert all(v.status.value == "pending" for v in doc.views)
    assert not (root / "geometry").exists()
    assert not (root / "view_packets").exists()
    # re-prepare uses the new camera set
    ctrl.action("next")
    ctrl.action("next")
    cams = json.loads((root / "geometry" / "cameras.json").read_text(encoding="utf-8"))["cameras"]
    assert [c["name"] for c in cams] == ["front", "back", "top"]


def test_api_view_selection_and_catalog(workspace: Path):
    client = TestClient(create_app())
    cat = client.get("/api/views/catalog")
    assert cat.status_code == 200
    data = cat.json()
    assert data["min_views"] == MIN_VIEWS
    assert len(data["recommended"]) == 6
    assert len(data["views"]) == 10

    r = client.post("/api/runs", json={
        "demo": True, "demo_sample": "synthetic", "name": "api_views",
        "provider": "demo", "auto_approve": True, "views": 6,
        "view_names": ["front", "back", "left"],
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["settings"]["view_names"] == ["front", "back", "left"]
    assert [v["name"] for v in run["views"]] == ["front", "back", "left"]

    bad = client.post("/api/runs", json={
        "demo": True, "demo_sample": "synthetic", "name": "api_views_bad",
        "provider": "demo", "views": 6, "view_names": ["front", "back"],
    })
    assert bad.status_code == 400

    upd = client.post(f"/api/runs/{run_id}/settings",
                      json={"view_names": ["front", "back", "left", "front_left"]})
    assert upd.status_code == 200, upd.text
    assert upd.json()["settings"]["view_names"] == ["front", "back", "left", "front_left"]
