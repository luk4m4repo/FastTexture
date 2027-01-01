"""Complete offline demo: full run with zero network, zero paid calls."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import small_settings

from fasttexture.core.schemas import RunState
from fasttexture.pipeline.controller import RunController, create_run


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    """Any real HTTP call during these tests is a failure."""

    def blocked(*_args, **_kwargs):
        raise AssertionError("network access attempted in offline demo test")

    import httpx

    monkeypatch.setattr(httpx.Client, "request", blocked)
    monkeypatch.setattr(httpx.Client, "send", blocked)


def test_demo_completes_offline(workspace: Path):
    from fasttexture.cli import cmd_demo

    class Args:
        workspace = None
        name = "demo_sample"
        views = 6
        seed = 0
        sample = "synthetic"

    assert cmd_demo(Args()) == 0

    runs = sorted(p for p in (workspace / "runs").iterdir() if p.is_dir())
    assert len(runs) == 1
    run_root = runs[0]

    import json

    doc = json.loads((run_root / "run.json").read_text(encoding="utf-8"))
    assert doc["state"] == RunState.DONE.value
    assert doc["budget"]["paid_calls"] == 0
    assert all(n["status"] == "done" for n in doc["nodes"]), \
        [n["id"] for n in doc["nodes"] if n["status"] != "done"]
    assert doc["latest_bake"] == 1
    assert doc["share"]["path"] == "share"

    # required artifacts on disk
    for rel in (
        "RUN.md",
        "art_direction.md",
        "run.json",
        "geometry/mesh_packet.npz",
        "geometry/cameras.json",
        "geometry/materials.json",
        "view_packets/clay_turnaround.png",
        "bake/v1/BaseColor.png",
        "bake/v1/Roughness.png",
        "bake/v1/Metallic.png",
        "bake/v1/Normal.png",
        "bake/v1/AO.png",
        "bake/v1/coverage.png",
        "bake/v1/bake_recipe.json",
        "bake/v1/coverage_report.json",
        "package/manifest.md",
        "package/contact_sheet.png",
        "package/preview.glb",
        "package/preview.png",
        "share/index.html",
        "share/serve.py",
        "share/share_data.json",
    ):
        assert (run_root / rel).exists(), f"missing artifact: {rel}"

    # final textures exist for every map
    textures = list((run_root / "package" / "textures").glob("*_BaseColor.png"))
    assert textures, "BaseColor texture missing"

    # RUN.md carries the human next action
    run_md = (run_root / "RUN.md").read_text(encoding="utf-8")
    assert "## Next action" in run_md
    assert "Done" in run_md

    # view count and acceptance
    views = doc["views"]
    assert len(views) == 6
    assert all(v["status"] == "accepted" for v in views)
    assert all(v["registration"] and v["registration"]["iou"] > 0.85 for v in views)

    # every generated view is clearly labeled non-AI (provenance)
    prov_files = list(run_root.glob("generated_views/*/v*/provenance.json"))
    assert prov_files
    import json as _json

    for p in prov_files:
        prov = _json.loads(p.read_text(encoding="utf-8"))
        assert prov["ai"] is False
        assert prov["paid"] is False
        assert "NOT AI" in prov.get("note", "") or prov["ai"] is False


def test_demo_images_are_badged_non_ai(workspace: Path):
    """The synthetic views carry a visible NON-AI badge."""
    import numpy as np
    from PIL import Image

    run_id = create_run(workspace, name="badge", demo=True, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    for _ in range(10):
        if ctrl.load().style_sheet:
            break
        ctrl.action("next")
    doc = ctrl.load()
    assert doc.style_sheet
    img = np.asarray(Image.open(ctrl.dir / doc.style_sheet).convert("RGB"))
    # the badge draws bright yellow text on a dark strip in a corner
    yellow = ((img[..., 0] > 200) & (img[..., 1] > 170) & (img[..., 2] < 130)).sum()
    assert yellow > 20, "style sheet should carry the DEMO/NOT AI badge"
