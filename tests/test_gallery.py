"""Gallery index: every image artifact tagged for category/view/version filters."""
from __future__ import annotations

import json
import types
from pathlib import Path

from fasttexture.core.gallery import build_gallery


def test_gallery_lists_generated_iterations(tmp_path: Path):
    root = tmp_path / "run"
    v1 = root / "generated_views" / "front" / "v1"
    v2 = root / "generated_views" / "front" / "v2"
    st = root / "generated_views" / "style" / "v2"
    for d in (v1, v2, st):
        d.mkdir(parents=True)
        (d / "image.jpg").write_bytes(b"fake")
    (v1 / "provenance.json").write_text(json.dumps({"provider": "opencode", "at": "2026-01-01T00:00:00Z"}))
    (v1 / "prompt.txt").write_text("exact prompt text")
    (v1 / "refs.json").write_text(json.dumps({"refs": ["view_packets/front/clay.png"]}))
    (v2 / "locked.png").write_bytes(b"fake")
    (v2 / "registration_overlay.png").write_bytes(b"fake")
    (v2 / "registration.json").write_text(json.dumps({"decision": "accept", "iou": 0.9}))

    doc = types.SimpleNamespace(
        style_sheet="generated_views/style/v2/image.jpg",
        latest_bake=None,
        refs=[],
        views=[
            types.SimpleNamespace(name="front", generated="generated_views/front/v2/image.jpg",
                                  status=types.SimpleNamespace(value="accepted"),
                                  registration=types.SimpleNamespace(overlay=None), pbr=None),
        ],
    )
    gal = build_gallery(root, doc)
    by_img = {it["image"]: it for it in gal["items"]}
    assert "generated_views/style/v2/image.jpg" in by_img
    look = by_img["generated_views/style/v2/image.jpg"]
    assert look["category"] == "look" and look["version"] == 2 and look["current"] is True

    f1 = by_img["generated_views/front/v1/image.jpg"]
    f2 = by_img["generated_views/front/v2/image.jpg"]
    assert f1["category"] == "views"
    assert f1["prompt"] == "exact prompt text"
    assert f1["refs"] == ["view_packets/front/clay.png"]
    assert f1["current"] is False
    assert f2["current"] is True and f2["version"] == 2
    # registration overlay is listed in its own category
    assert gal["categories"]["registration"] == 1
    assert gal["count"] == len(gal["items"])


def test_gallery_includes_bake_pbr_and_package_images(tmp_path: Path):
    root = tmp_path / "run"
    for rel in (
        "bake/v1/BaseColor.png", "bake/v1/Roughness.png", "bake/v2/BaseColor.png",
        "pbr_packets/front/roughness.png", "pbr_packets/front/normal.png",
        "view_packets/front/clay.png", "view_packets/clay_turnaround.png",
        "package/preview.png", "refs/ref1.png",
    ):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    doc = types.SimpleNamespace(style_sheet=None, latest_bake=2, refs=["refs/ref1.png"], views=[])
    gal = build_gallery(root, doc)
    cats = gal["categories"]
    assert cats.get("bake") == 3
    assert cats.get("pbr") == 2
    assert cats.get("clay") == 2
    assert cats.get("package") == 1
    assert cats.get("references") == 1
    bakes = [i for i in gal["items"] if i["category"] == "bake"]
    assert [i["current"] for i in bakes if i["image"].endswith("BaseColor.png")] == [False, True]
