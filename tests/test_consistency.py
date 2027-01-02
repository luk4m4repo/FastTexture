"""Cross-view consistency: design anchors, shared albedo, curvature guides,
palette locking, overlap-conflict detection and 3D visibility ordering."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from conftest import small_settings

from fasttexture.core.schemas import RunState
from fasttexture.geometry.curvature import curvature_guide, vertex_curvature
from fasttexture.geometry.mesh import Mesh
from fasttexture.geometry.raster import BG_COLOR, rasterize_view
from fasttexture.pipeline import palette as palette_mod
from fasttexture.pipeline import prompts
from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.providers.base import ImageResult
from fasttexture.providers.image.demo import DemoImageProvider


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
class ReqRecorder:
    """Provider wrapper recording (kind, view, prompt, refs, meta)."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.requests: list[dict] = []

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def paid(self) -> bool:
        return getattr(self.inner, "paid", False)

    def available(self) -> bool:
        return self.inner.available()

    def generate(self, req):
        self.requests.append({
            "kind": req.kind, "view": req.view, "prompt": req.prompt,
            "refs": [Path(p).name for p in req.refs],
            "ref_paths": [str(p) for p in req.refs],
            "meta": dict(req.meta),
        })
        return self.inner.generate(req)


def _advance_until(ctrl: RunController, pred, limit: int = 30):
    for _ in range(limit):
        doc = ctrl.load()
        if pred(doc):
            return doc
        ctrl.action("next")
    raise AssertionError(f"run stuck at {ctrl.load().state.value}")


# --------------------------------------------------------------------------- #
# design anchor layout / prompt / panel cropping
# --------------------------------------------------------------------------- #
def test_design_anchor_layout_plan():
    six = prompts.plan_design_anchors(["front", "back", "right", "left", "top", "bottom"])
    assert len(six) == 2
    assert six[0]["views"] == ["front", "right", "back", "left"]
    assert (six[0]["cols"], six[0]["rows"]) == (2, 2)
    assert six[1]["views"] == ["top", "bottom"]
    assert (six[1]["cols"], six[1]["rows"]) == (2, 2)

    ten = prompts.plan_design_anchors([
        "front", "back", "right", "left", "top", "bottom",
        "front_left", "front_right", "back_left", "back_right",
    ])
    # diagonals never trigger an extra paid sheet
    assert [s["views"] for s in ten] == [
        ["front", "right", "back", "left"], ["top", "bottom"]]

    three = prompts.plan_design_anchors(["front", "back", "top"])
    assert len(three) == 1 and three[0]["views"] == ["front", "back", "top"]

    # fewer than 4 axis views: free slots filled with the other selected views
    filled = prompts.plan_design_anchors(["front", "front_left", "front_right"])
    assert len(filled) == 1
    assert filled[0]["views"] == ["front", "front_left", "front_right"]

    diag_only = prompts.plan_design_anchors(["front_left", "front_right", "back_left"])
    assert len(diag_only) == 1 and diag_only[0]["views"] == [
        "front_left", "front_right", "back_left"]


def test_design_sheet_prompt_and_panel_crop(tmp_path: Path):
    prompt = prompts.design_sheet_prompt("matte white shell", ["front", "right", "back", "left"], 2, 2)
    assert "2x2" in prompt
    assert "matte white shell" in prompt
    assert "no captions" in prompt.lower()
    assert "front view" in prompt and "left view" in prompt
    # crop each panel back out of a 2x2 sheet
    from PIL import Image

    sheet = Image.new("RGB", (400, 400), (24, 26, 30))
    colors = [(200, 20, 20), (20, 200, 20), (20, 20, 200), (200, 200, 20)]
    for i, c in enumerate(colors):
        col, row = i % 2, i // 2
        sheet.paste(Image.new("RGB", (200, 200), c), (col * 200, row * 200))
    sp = tmp_path / "sheet.png"
    sheet.save(sp)
    for i, c in enumerate(colors):
        out = prompts.style_panel_crop(sp, tmp_path / f"p{i}.png", i, 4, cols=2, rows=2)
        assert out is not None
        px = np.asarray(Image.open(out).convert("RGB"))[100, 100]
        assert tuple(int(x) for x in px) == c


# --------------------------------------------------------------------------- #
# curvature / cavity guides
# --------------------------------------------------------------------------- #
def _crease_mesh(n: int = 6) -> Mesh:
    """Floor (z=0) + wall (x=0) meeting in a concave 90-degree crease."""
    positions: list[tuple[float, float, float]] = []
    index: dict[tuple[float, float, float], int] = {}

    def vid(p):
        key = (round(p[0], 6), round(p[1], 6), round(p[2], 6))
        if key not in index:
            index[key] = len(positions)
            positions.append(key)
        return index[key]

    faces: list[tuple[int, int, int]] = []
    ts = np.linspace(0.0, 1.0, n)
    for j in range(n - 1):
        for i in range(n - 1):
            # floor: (x=t_i in [0,1], y=t_j, z=0), normal +z
            a = vid((ts[i], ts[j], 0.0))
            b = vid((ts[i + 1], ts[j], 0.0))
            c = vid((ts[i + 1], ts[j + 1], 0.0))
            d = vid((ts[i], ts[j + 1], 0.0))
            faces += [(a, b, c), (a, c, d)]
            # wall: (x=0, y=t_j, z=t_i), normal +x
            a2 = vid((0.0, ts[j], ts[i]))
            b2 = vid((0.0, ts[j + 1], ts[i]))
            c2 = vid((0.0, ts[j + 1], ts[i + 1]))
            d2 = vid((0.0, ts[j], ts[i + 1]))
            faces += [(a2, b2, c2), (a2, c2, d2)]
    mesh = Mesh(
        positions=positions,
        texcoords=[(0.0, 0.0)] * len(positions),
        normals=[],
        faces=faces,
        face_material=[0] * len(faces),
        materials=["default"],
        source="crease",
    )
    mesh.finalize()
    return mesh


def test_vertex_curvature_marks_concave_crease_and_leaves_flat_plane_grey():
    mesh = _crease_mesh(6)
    convex, concave = vertex_curvature(mesh)
    assert convex.shape == (len(mesh.verts),)
    assert float(concave.max()) > 0.5, "concave crease must be detected"
    # vertices on the crease (x=0, z=0) carry the concavity signal
    on_crease = [i for i, v in enumerate(mesh.verts)
                 if abs(v[0]) < 1e-6 and abs(v[2]) < 1e-6]
    far_floor = [i for i, v in enumerate(mesh.verts)
                 if v[0] > 0.6 and v[2] < 1e-6]
    if far_floor:
        assert float(concave[on_crease].mean()) > float(concave[far_floor].mean())

    # guide image from an oblique camera that actually sees both planes
    eye = np.asarray([0.65, -0.65, 0.55], dtype=np.float64)
    eye /= np.linalg.norm(eye)
    up = np.asarray([0.0, 0.0, 1.0])
    right = np.cross(eye, up)
    right /= np.linalg.norm(right)
    cam_up = np.cross(right, eye)
    cam = {
        "name": "oblique", "eye_dir": eye.tolist(), "forward": (-eye).tolist(),
        "right": right.tolist(), "up": cam_up.tolist(), "center": [0.5, 0.5, 0.5],
        "ortho_half": 1.2, "projection": "orthographic",
    }
    r = rasterize_view(mesh, cam, 64, want_guides=True)
    guide = curvature_guide(mesh, convex, concave, r, 64)
    assert guide.shape == (64, 64, 3)
    assert tuple(int(x) for x in guide[0, 0]) == BG_COLOR
    inside = guide[r["mask"]]
    assert inside.shape[0] > 100
    assert not np.allclose(inside, inside[0]), "guide must carry curvature variation"
    flat_like = np.abs(inside.astype(float) - 128.0).max(axis=1)
    crease_like = np.abs(inside.astype(float) - np.asarray([18.0, 34.0, 58.0])).max(axis=1)
    assert (flat_like < 20).any() and (crease_like < 120).any()


# --------------------------------------------------------------------------- #
# palette locking
# --------------------------------------------------------------------------- #
def test_palette_extraction_and_gentle_anchoring():
    rng = np.random.default_rng(3)
    swatches = [(235, 235, 232), (30, 32, 38), (222, 120, 40), (60, 110, 180)]
    chunks = []
    for c in swatches:
        arr = np.clip(np.asarray(c)[None, :] + rng.normal(0, 6, (1500, 3)), 0, 255)
        chunks.append(arr.astype(np.uint8))
    pal = palette_mod.extract_palette(chunks, colors=4, seed=0)
    assert len(pal["swatches"]) == 4
    assert len(pal["weights"]) == 4 and abs(sum(pal["weights"]) - 1.0) < 1e-3

    # a drifted (washed-out grey-blue) view of the same object
    img = np.zeros((96, 96, 3), np.uint8)
    img[:] = (20, 22, 26)                            # background stays untouched
    mask = np.zeros((96, 96), bool)
    mask[16:80, 16:80] = True
    img[mask] = (120, 126, 140)
    assert np.array_equal(img, palette_mod.anchor_to_palette(img, mask, pal, 0.0))
    anchored = palette_mod.anchor_to_palette(img, mask, pal, 0.5)
    assert np.array_equal(anchored[~mask], img[~mask]), "background must not change"
    lab_before = palette_mod.rgb_to_lab(img[mask].astype(float)).mean(axis=0)
    lab_after = palette_mod.rgb_to_lab(anchored[mask].astype(float)).mean(axis=0)
    pal_mean = np.asarray(pal["lab_mean"], float)
    d_before = float(np.linalg.norm(lab_before - pal_mean))
    d_after = float(np.linalg.norm(lab_after - pal_mean))
    assert d_after < d_before, "anchoring should move the view toward the design palette"


# --------------------------------------------------------------------------- #
# end-to-end consistency pipeline
# --------------------------------------------------------------------------- #
def test_design_seed_conditioning_and_guides_end_to_end(workspace: Path):
    rec = ReqRecorder(DemoImageProvider())
    run_id = create_run(workspace, name="consistency", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, views=6,
                        settings=small_settings())
    ctrl = RunController(run_id, image_provider=rec)
    doc = _advance_until(ctrl, lambda d: d.state == RunState.VIEWS
                         and all(v.generated for v in d.views))
    root = ctrl.dir

    # 1) two design anchor sheets (2x2 sides + top/bottom)
    assert len(doc.design_sheets) == 2
    assert doc.design_sheets[0]["views"] == ["front", "right", "back", "left"]
    assert doc.design_sheets[1]["views"] == ["top", "bottom"]
    for sheet in doc.design_sheets:
        assert (root / sheet["path"]).is_file()
        assert (sheet["cols"], sheet["rows"]) == (2, 2)
    style_calls = [r for r in rec.requests if r["kind"] == "style_sheet"]
    assert len(style_calls) == 2
    # the design sheet prompt asks for one coherent paint scheme, no labels
    assert "SAME paint scheme" in style_calls[0]["prompt"]
    assert "no captions" in style_calls[0]["prompt"].lower()

    # 2) palette extracted from the design panels + curvature guides rendered
    assert doc.design_palette and len(doc.design_palette) >= 2
    assert (root / "design" / "palette.json").is_file()
    for v in doc.views:
        assert (root / "view_packets" / v.name / "curvature.png").is_file()

    # 3) anchor views generated first, in design sheet order
    view_calls = [r for r in rec.requests if r["kind"] == "view"]
    assert [r["view"] for r in view_calls] == [
        "front", "right", "back", "left", "top", "bottom"]

    # 4) every view request carries design panel + current albedo + curvature
    for r in view_calls:
        names = r["refs"]
        assert names[0] == "clay.png", "clay must stay the authoritative FIRST ref"
        assert "design_panel.png" in names
        assert "albedo_condition.png" in names
        assert "curvature.png" in names
        assert "CURRENT ALBEDO" in r["prompt"]
        assert "CURVATURE" in r["prompt"]
        assert "CURRENT ALBEDO" in r["prompt"] and "design panel" in r["prompt"].lower()

    # 5) shared albedo seed exists and accumulates every accepted view
    meta = json.loads((root / "shared_albedo" / "meta.json").read_text(encoding="utf-8"))
    assert meta["seed_views"] == ["front", "right", "back", "left", "top", "bottom"]
    assert set(meta["order"]) == {v.name for v in doc.views}
    assert (root / "shared_albedo" / "atlas.png").is_file()
    assert (root / "shared_albedo" / "known.png").is_file()
    assert doc.shared_albedo and doc.shared_albedo["res"] == 256
    assert all(v.conflict and not v.conflict["conflict"] for v in doc.views)
    # anchored copies were stored for projection
    for v in doc.views:
        assert (root / "view_packets" / v.name / "anchored.png").is_file()


def test_non_anchor_views_use_shared_albedo_without_design_panel(workspace: Path):
    rec = ReqRecorder(DemoImageProvider())
    settings = small_settings()
    settings.view_names = ["front", "back", "left", "top", "front_left"]
    settings.views = 5
    run_id = create_run(workspace, name="non_anchor", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, settings=settings)
    ctrl = RunController(run_id, image_provider=rec)
    _advance_until(ctrl, lambda d: d.state == RunState.VIEWS
                   and all(v.generated for v in d.views))
    view_calls = [r for r in rec.requests if r["kind"] == "view"]
    assert {r["view"] for r in view_calls} == {"front", "back", "left", "top", "front_left"}
    diag = next(r for r in view_calls if r["view"] == "front_left")
    assert "design_panel.png" not in diag["refs"]
    assert "albedo_condition.png" in diag["refs"]
    assert "curvature.png" in diag["refs"]
    assert "CURRENT ALBEDO" in diag["prompt"]
    # anchor views precede the non-anchor diagonal
    assert view_calls[-1]["view"] == "front_left"
    assert (ctrl.dir / "view_packets" / "front_left" / "albedo_condition.png").is_file()


class TintingDemo:
    """Wraps DemoImageProvider and inverts/tints selected view attempts."""

    def __init__(self, bad_views: dict[str, int]) -> None:
        self.inner = DemoImageProvider()
        self.bad_views = dict(bad_views)       # view -> number of attempts to corrupt
        self.attempts: dict[str, int] = {}

    @property
    def name(self) -> str:
        return "demo"

    paid = False

    def available(self) -> bool:
        return True

    def generate(self, req):
        result = self.inner.generate(req)
        if req.kind != "view" or req.view not in self.bad_views:
            return result
        n = self.attempts.get(req.view, 0) + 1
        self.attempts[req.view] = n
        if n > self.bad_views[req.view]:
            return result
        import io

        from PIL import Image

        img = np.asarray(Image.open(io.BytesIO(result.data)).convert("RGB")).copy()
        clay = req.meta.get("clay") if isinstance(req.meta, dict) else None
        mask_path = Path(clay).with_name("mask.png") if clay else None
        if mask_path is not None and mask_path.exists():
            mask = np.asarray(Image.open(mask_path).convert("L")) > 127
            h, w = min(mask.shape[0], img.shape[0]), min(mask.shape[1], img.shape[1])
            m = mask[:h, :w]
            sub = img[:h, :w]
            # strong hue shift inside the silhouette only (keeps shape/registration)
            tint = sub[..., ::-1].astype(np.int16)
            tint = np.clip(tint + np.array([40, -80, 90]), 0, 255).astype(np.uint8)
            sub[m] = tint[m]
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, format="PNG")
        return ImageResult(data=buf.getvalue(), mime="image/png",
                           provenance=dict(result.provenance), paid=False, cost_usd=0.0)


def test_overlap_conflict_auto_retries_once_then_accepts(workspace: Path):
    prov = TintingDemo({"right": 1})
    run_id = create_run(workspace, name="conflict_retry", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, views=6,
                        settings=small_settings())
    ctrl = RunController(run_id, image_provider=prov)
    doc = _advance_until(ctrl, lambda d: d.state == RunState.VIEWS
                         and all(v.generated for v in d.views))
    assert prov.attempts.get("right") == 2, "conflicting view must be auto-retried once"
    right = doc.view("right")
    assert right.status.value == "accepted"
    assert right.conflict is not None
    assert right.conflict.get("retried") is True
    assert right.conflict.get("conflict") is False
    meta = json.loads((ctrl.dir / "shared_albedo" / "meta.json").read_text(encoding="utf-8"))
    assert "right" in meta["order"]
    assert not meta["conflicts"]


def test_overlap_conflict_flags_for_review_and_does_not_pollute_atlas(workspace: Path):
    prov = TintingDemo({"right": 99})      # always conflicts
    run_id = create_run(workspace, name="conflict_flag", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, views=6,
                        settings=small_settings())
    ctrl = RunController(run_id, image_provider=prov)
    for _ in range(12):
        doc = ctrl.load()
        if doc.view("right").conflict and doc.view("right").conflict.get("conflict"):
            break
        res = ctrl.action("next")
        if doc.state == RunState.VIEWS and all(
                v.status.value in {"accepted", "needs_review", "rejected"} for v in doc.views):
            break
    doc = ctrl.load()
    right = doc.view("right")
    assert prov.attempts.get("right") == 2, "auto retry only once"
    assert right.status.value == "needs_review", "persistent conflict must be flagged for review"
    assert "overlap conflict" in (right.note or "").lower()
    assert right.conflict and right.conflict["conflict"] is True
    assert right.conflict.get("retried") is True
    # the conflicting attempt is NOT committed to the shared albedo
    meta = json.loads((ctrl.dir / "shared_albedo" / "meta.json").read_text(encoding="utf-8"))
    assert "right" not in meta["order"]
    assert "right" in meta["conflicts"]
    assert doc.state == RunState.VIEWS
    # Next pauses while a conflict is unresolved (no albedo preview yet)
    res = ctrl.action("next")
    assert "conflict" in res["message"].lower()
    assert ctrl.load().albedo_preview is None

    # operator accepts the view explicitly -> resolved + projected (unknown texels)
    res = ctrl.action("accept_view", view="right")
    doc = ctrl.load()
    right = doc.view("right")
    assert right.status.value == "accepted"
    assert right.conflict and right.conflict.get("resolved") is True
    meta = json.loads((ctrl.dir / "shared_albedo" / "meta.json").read_text(encoding="utf-8"))
    assert "right" in meta["order"]
    # Next can now proceed to the Albedo Preview
    _advance_until(ctrl, lambda d: d.state == RunState.ALBEDO_REVIEW)
    assert ctrl.load().albedo_preview is not None


def test_ten_view_order_and_diagonal_conditioning(workspace: Path):
    rec = ReqRecorder(DemoImageProvider())
    settings = small_settings()
    settings.views = 10
    run_id = create_run(workspace, name="ten_views", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, settings=settings)
    ctrl = RunController(run_id, image_provider=rec)
    doc = _advance_until(ctrl, lambda d: d.state == RunState.VIEWS
                         and all(v.generated for v in d.views))
    assert len(doc.design_sheets) == 2   # no extra sheet for diagonals
    view_calls = [r for r in rec.requests if r["kind"] == "view"]
    order = [r["view"] for r in view_calls]
    assert order[:6] == ["front", "right", "back", "left", "top", "bottom"]
    assert set(order[6:]) == {"front_left", "front_right", "back_left", "back_right"}
    for r in view_calls:
        if r["view"] in {"front_left", "front_right", "back_left", "back_right"}:
            assert "design_panel.png" not in r["refs"]
            assert "albedo_condition.png" in r["refs"]
            assert "CURVATURE" in r["prompt"]
        else:
            assert "design_panel.png" in r["refs"]
    assert doc.shared_albedo and len(doc.shared_albedo["views"]) == 10


def test_ref_fit_labelled_sheet_mentions_albedo_and_curvature(tmp_path: Path):
    from PIL import Image

    from fasttexture.pipeline.ref_fit import fit_refs_for_provider

    def ref(name: str, color) -> Path:
        p = tmp_path / name
        Image.new("RGB", (128, 128), color).save(p, format="PNG")
        return p

    refs = [
        ref("clay.png", (30, 30, 30)),
        ref("design_panel.png", (200, 200, 200)),
        ref("albedo_condition.png", (120, 130, 140)),
        ref("curvature.png", (128, 128, 128)),
    ]
    out, prompt = fit_refs_for_provider(kind="view", view="front", prompt="BASE",
                                        refs=refs, max_refs=2, run_root=tmp_path)
    assert len(out) == 2
    assert "CURRENT ALBEDO" in prompt
    assert "CURVATURE" in prompt
    out1, prompt1 = fit_refs_for_provider(kind="view", view="right", prompt="BASE",
                                          refs=refs, max_refs=1, run_root=tmp_path)
    assert len(out1) == 1
    assert "CURRENT ALBEDO" in prompt1 and "CURVATURE" in prompt1
