"""Palette extraction + gentle palette locking (Lab colour statistics).

The design anchor sheet defines the canonical palette once.  Each generated
view is anchored gently towards it before projection into the shared albedo so
white cannot drift to grey / bronze to rust from one view to the next, while
local detail (patterns, decals, wear) is preserved.
"""
from __future__ import annotations

import numpy as np

# D65 reference white
_WHITE = np.array([0.95047, 1.0, 1.08883], np.float64)


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB uint8/float 0-255 → CIE Lab (D65)."""
    arr = np.asarray(rgb, np.float64) / 255.0
    lin = np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)
    xyz = lin @ np.array([
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ], np.float64).T
    xyz = xyz / _WHITE
    f = np.where(xyz > 0.008856, np.cbrt(np.maximum(xyz, 0.0)), 7.787 * xyz + 16.0 / 116.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    """CIE Lab (D65) → sRGB uint8 (0-255)."""
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0
    f = np.stack([fx, fy, fz], axis=-1)
    inv = np.where(f ** 3 > 0.008856, f ** 3, (f - 16.0 / 116.0) / 7.787)
    xyz = inv * _WHITE
    lin = xyz @ np.array([
        [3.2404542, -1.5371385, -0.4985314],
        [-0.9692660, 1.8760108, 0.0415560],
        [0.0556434, -0.2040259, 1.0572252],
    ], np.float64).T
    lin = np.clip(lin, 0.0, 1.0)
    srgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1.0 / 2.4) - 0.055)
    return np.clip(srgb * 255.0 + 0.5, 0, 255).astype(np.uint8)


def delta_e(lab_a: np.ndarray, lab_b: np.ndarray) -> np.ndarray:
    """Plain CIE76 ΔE between two Lab arrays (broadcastable)."""
    return np.linalg.norm(np.asarray(lab_a, np.float64) - np.asarray(lab_b, np.float64), axis=-1)


def _kmeans(pixels: np.ndarray, k: int, seed: int = 0, iters: int = 14) -> tuple[np.ndarray, np.ndarray]:
    """Small deterministic k-means++ on RGB pixels → (centers [k,3], weights [k])."""
    n = len(pixels)
    k = max(1, min(k, n))
    rng = np.random.default_rng(1701 + seed)
    # k-means++ init
    centers = np.empty((k, 3), np.float64)
    centers[0] = pixels[rng.integers(0, n)]
    d2 = np.sum((pixels - centers[0]) ** 2, axis=1)
    for c in range(1, k):
        total = d2.sum()
        if total <= 1e-9:
            centers[c] = pixels[rng.integers(0, n)]
        else:
            probs = d2 / total
            idx = int(rng.choice(n, p=probs))
            centers[c] = pixels[idx]
        d2 = np.minimum(d2, np.sum((pixels - centers[c]) ** 2, axis=1))
    labels = np.zeros(n, np.int64)
    for _ in range(iters):
        dist = np.sum((pixels[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        labels = dist.argmin(axis=1)
        moved = False
        for c in range(k):
            sel = labels == c
            if sel.any():
                new_c = pixels[sel].mean(axis=0)
                if np.abs(new_c - centers[c]).max() > 1e-3:
                    moved = True
                centers[c] = new_c
        if not moved:
            break
    counts = np.bincount(labels, minlength=k).astype(np.float64)
    order = np.argsort(-counts)
    return centers[order], (counts[order] / max(1.0, counts.sum()))


def extract_palette(pixel_arrays: list[np.ndarray], colors: int = 6, seed: int = 0,
                    max_samples: int = 24000) -> dict:
    """Extract a canonical palette from masked object pixels of the design sheets.

    ``pixel_arrays`` are lists of Nx3 RGB uint8 pixels.  Returns a JSON-able
    dict with RGB swatches, weights and Lab statistics.
    """
    chunks = [np.asarray(a, np.float64).reshape(-1, 3) for a in pixel_arrays if len(a)]
    if not chunks:
        return {"swatches": [], "weights": [], "lab_mean": [50.0, 0.0, 0.0],
                "lab_std": [10.0, 1.0, 1.0]}
    pixels = np.concatenate(chunks, axis=0)
    if len(pixels) > max_samples:
        rng = np.random.default_rng(7)
        idx = rng.choice(len(pixels), size=max_samples, replace=False)
        pixels = pixels[idx]
    k = min(colors, max(1, len(pixels) // 64))
    centers, weights = _kmeans(pixels, k, seed=seed)
    swatches = np.clip(centers + 0.5, 0, 255).astype(np.uint8)
    lab = rgb_to_lab(swatches.astype(np.float64))
    w = weights / max(weights.sum(), 1e-9)
    lab_mean = (lab * w[:, None]).sum(axis=0)
    lab_var = (((lab - lab_mean) ** 2) * w[:, None]).sum(axis=0)
    lab_std = np.sqrt(np.maximum(lab_var, 1e-6))
    return {
        "swatches": swatches.tolist(),
        "weights": [round(float(x), 5) for x in w],
        "lab_mean": [round(float(x), 3) for x in lab_mean],
        "lab_std": [round(float(x), 3) for x in lab_std],
    }


def anchor_to_palette(rgb: np.ndarray, mask: np.ndarray, palette: dict,
                      strength: float = 0.45) -> np.ndarray:
    """Gently anchor object pixels' Lab statistics to the design palette.

    Keeps local detail: only the global low-frequency colour distribution is
    nudged toward the design palette (``strength`` 0..1).  Pixels outside
    ``mask`` are returned unchanged.
    """
    out = np.array(rgb, dtype=np.uint8, copy=True)
    if strength <= 0 or not palette or not palette.get("swatches"):
        return out
    mask = np.asarray(mask, bool)
    if out.ndim != 3 or out.shape[2] < 3:
        return out
    if int(mask.sum()) < 64:
        return out
    try:
        lab = rgb_to_lab(out[..., :3])
        obj = lab[mask]
        mean = obj.mean(axis=0)
        std = np.maximum(obj.std(axis=0), 1e-3)
        pal_mean = np.asarray(palette["lab_mean"], np.float64)
        pal_std = np.maximum(np.asarray(palette["lab_std"], np.float64), 1e-3)
        chan_w = np.array([0.5, 1.0, 1.0], np.float64)   # be gentler on lightness
        s = np.clip(strength, 0.0, 1.0) * chan_w
        ratio = np.clip(pal_std / std, 0.5, 2.0)
        scale = 1.0 + s * (ratio - 1.0)
        shift = s * (pal_mean - mean)
        new_lab = (lab - mean[None, None, :]) * scale[None, None, :] + (mean + shift)[None, None, :]
        # keep lightness sane while keeping hue/chroma anchored
        new_lab[..., 0] = np.clip(new_lab[..., 0], 0.0, 100.0)
        anchored = lab_to_rgb(new_lab)
        out[mask] = anchored[mask]
    except Exception:  # pragma: no cover - colour stats are best-effort
        return out
    return out
