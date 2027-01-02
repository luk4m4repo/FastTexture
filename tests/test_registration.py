"""Registration: shifted/deformed generated views are rejected before PBR."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from fasttexture.pipeline.registration import register_view


def _make_pair(tmp_path: Path, *, shift: int = 0, stretch: float = 1.0,
               size: int = 128) -> tuple[Path, Path]:
    """Clay mask + matching synthetic generated image (optionally perturbed)."""
    yy, xx = np.mgrid[0:size, 0:size]
    cx = cy = size // 2
    r = size * 0.32
    clay = ((xx - cx) ** 2 + (yy - cy) ** 2) <= r * r

    # generated: same disc, shifted and/or stretched, on the clay background
    gx = (xx - shift - cx) / stretch + cx
    gy = (yy - cy) / stretch + cy
    gen_obj = ((gx - cx) ** 2 + (gy - cy) ** 2) <= r * r
    gen = np.full((size, size, 3), 24, np.uint8)
    gen[gen_obj] = (210, 120, 60)

    clay_path = tmp_path / "mask.png"
    Image.fromarray((clay.astype(np.uint8)) * 255).save(clay_path)
    gen_path = tmp_path / "gen.png"
    Image.fromarray(gen).save(gen_path)
    return gen_path, clay_path


def test_identical_view_is_accepted(tmp_path: Path):
    gen, mask = _make_pair(tmp_path)
    reg = register_view(gen, mask, view_name="front")
    assert reg.decision == "accept"
    assert reg.iou > 0.95
    assert reg.aspect_ok


def test_small_shift_is_corrected_and_accepted(tmp_path: Path):
    # 4 px on a 128 px frame with an 82 px disc ≈ within the 12% tolerance
    gen, mask = _make_pair(tmp_path, shift=4)
    reg = register_view(gen, mask, view_name="front")
    assert reg.decision == "accept", reg.reason
    assert reg.iou > 0.9


def test_large_shift_is_rejected(tmp_path: Path):
    # 40 px ≈ 36% of the silhouette — far beyond registration tolerance
    gen, mask = _make_pair(tmp_path, shift=40)
    reg = register_view(gen, mask, view_name="front")
    assert reg.decision == "reject"
    assert "mismatch" in reg.reason or "IoU" in reg.reason
    assert reg.iou < 0.75


def test_deformed_geometry_is_rejected(tmp_path: Path):
    gen, mask = _make_pair(tmp_path, stretch=1.45)   # 45% wider object
    reg = register_view(gen, mask, view_name="front")
    assert reg.decision == "reject"
    assert reg.iou < 0.75


def test_empty_silhouette_is_rejected(tmp_path: Path):
    gen, mask = _make_pair(tmp_path)
    blank = np.full((128, 128, 3), 24, np.uint8)
    blank_path = tmp_path / "blank.png"
    Image.fromarray(blank).save(blank_path)
    reg = register_view(blank_path, mask, view_name="front")
    assert reg.decision == "reject"
    assert "silhouette" in reg.reason


def test_overlay_written(tmp_path: Path):
    gen, mask = _make_pair(tmp_path, shift=40)
    overlay = tmp_path / "overlay.png"
    register_view(gen, mask, overlay_path=overlay, view_name="front")
    assert overlay.exists()
    img = np.asarray(Image.open(overlay))
    assert img.shape == (128, 128, 3)


def test_silhouette_lock_snaps_generated_to_clay_mask(tmp_path: Path):
    from fasttexture.pipeline.registration import lock_view_to_clay

    gen, mask = _make_pair(tmp_path, shift=4)
    reg = register_view(gen, mask, view_name="front")
    out = tmp_path / "locked.png"
    lock_view_to_clay(gen, mask, scale=reg.scale, offset_x=reg.offset[0],
                      offset_y=reg.offset[1], out_path=out)
    locked = np.asarray(Image.open(out).convert("RGB"))
    clay = np.asarray(Image.open(mask)) > 127
    assert locked.shape[:2] == clay.shape
    # outside the clay mask is plain background; inside has object colour
    outside = locked[~clay]
    assert (outside == outside[0]).all()
    inside = locked[clay]
    assert float((inside != outside[0]).any(axis=1).mean()) > 0.9


def test_soft_shadow_gradient_background_does_not_become_foreground(tmp_path: Path):
    """AI renders add a soft contact shadow/vignette: only the object silhouette
    should be extracted (regression: front view was rejected with a huge blob)."""
    from fasttexture.pipeline.registration import extract_silhouette, register_view

    size = 256
    yy, xx = np.mgrid[0:size, 0:size]
    cx = cy = size // 2
    r = size * 0.22
    dist = np.hypot(xx - cx, yy - cy)
    # background 24 with a soft darker shadow halo around the object (down to ~15)
    shadow = 9.0 * np.exp(-(dist ** 2) / (2 * (size * 0.22) ** 2))
    bg = np.clip(24.0 - shadow[..., None], 0, 255)
    img = np.repeat(bg.astype(np.uint8), 1, axis=2)
    img = np.repeat(img, 3, axis=2).copy()
    true_mask = dist <= r
    img[true_mask] = (210, 210, 208)
    mask = extract_silhouette(img, 30.0)
    inter = np.logical_and(mask, true_mask).sum()
    union = np.logical_or(mask, true_mask).sum()
    assert inter / union > 0.9, f"shadow leaked into silhouette (IoU {inter / union:.3f})"

    gen = tmp_path / "gen.png"
    clay = tmp_path / "clay.png"
    Image.fromarray(img).save(gen)
    Image.fromarray((true_mask.astype(np.uint8)) * 255).save(clay)
    reg = register_view(gen, clay, view_name="front")
    assert reg.decision == "accept", reg.reason
    assert reg.iou > 0.9


def test_dark_interior_is_not_treated_as_background(tmp_path: Path):
    """Dark object pixels close to the background colour must stay foreground."""
    from fasttexture.pipeline.registration import extract_silhouette

    bg = (23, 24, 28)
    img = np.zeros((128, 128, 3), np.uint8)
    img[:] = bg
    # dark navy hull: colour distance from bg is ~10 (well under old bg_tol=30)
    img[30:98, 20:110] = (31, 33, 41)
    mask = extract_silhouette(img, 30.0)
    assert mask[40, 60] and mask[80, 60]
    assert mask[30:98, 20:110].sum() > 0.9 * (68 * 90)
    assert not mask[10, 10]
