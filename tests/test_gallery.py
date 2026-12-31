"""Gallery index: iterations scanned from generated_views with metadata."""
from __future__ import annotations

import json
import types
from pathlib import Path

from fasttexture.core.gallery import build_gallery


def test_gallery_lists_style_and_view_iterations(tmp_path: Path):
    root = tmp_path / "run"
    v1 = root / "generated_views" / "front" / "v1"
    v2 = root / "generated_views" / "front" / "v2"
    st = root / "generated_views" / "style" / "v2"
    for d, name in ((v1, "image.jpg"), (v2, "image.jpg"), (st, "image.jpg")):
        d.mkdir(parents=True)
        (d / name).write_bytes(b"fake")
    (v1 / "provenance.json").write_text(json.dumps({"provider": "opencode", "at": "2026-01-01T00:00:00Z"}))
    (v1 / "prompt.txt").write_text("exact prompt text")
    (v1 / "refs.json").write_text(json.dumps({"refs": ["view_packets/front/clay.png"]}))
    (v2 / "locked.png").write_bytes(b"fake")
    (v2 / "registration.json").write_text(json.dumps({"decision": "accept", "iou": 0.9}))

    doc = types.SimpleNamespace(
        style_sheet="generated_views/style/v2/image.jpg",
        views=[
            types.SimpleNamespace(name="front", generated="generated_views/front/v2/locked.png",
                                  status=types.SimpleNamespace(value="accepted")),
        ],
    )
    gal = build_gallery(root, doc)
    assert gal["count"] == 3
    ids = [it["id"] for it in gal["items"]]
    assert ids == ["style/v2", "front/v1", "front/v2"]
    f1, f2 = gal["items"][1], gal["items"][2]
    assert f1["prompt"] == "exact prompt text"
    assert f1["refs"] == ["view_packets/front/clay.png"]
    assert f1["active"] is False
    assert f2["active"] is True
    assert f2["locked"] == "generated_views/front/v2/locked.png"
    assert f2["registration"]["iou"] == 0.9
