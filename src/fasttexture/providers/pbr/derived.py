"""Deterministic per-channel derived PBR fallback.

Always available, offline, no models: BaseColor keeps the original art
(preserve-art default), roughness/metallic come from material priors,
normal from the clay view-space guide, AO/height from depth, uncertainty
from luminance gradients.  Every channel records its provenance so the
baker and manifest can show exactly where a value came from.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ...core.errors import ProviderError
from ..base import PBRProvider, PBRRequest, PBRResult, now_iso

REQUIRED = ("basecolor", "roughness", "metallic", "normal", "ao", "height", "uncertainty")


def _load_rgb(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"))


def _load_gray(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"))


def _load_depth(path: Path) -> np.ndarray:
    return np.load(path).astype(np.float32)


def _fit_rgb(arr: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    h, w = shape
    if arr.shape[:2] == (h, w):
        return arr
    return np.asarray(Image.fromarray(arr).resize((w, h), Image.Resampling.BILINEAR))


def _fit_gray(arr: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    h, w = shape
    if arr.shape[:2] == (h, w):
        return arr
    return np.asarray(Image.fromarray(arr).resize((w, h), Image.Resampling.NEAREST))


def _fit_depth(arr: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    h, w = shape
    if arr.shape[:2] == (h, w):
        return arr
    return np.asarray(Image.fromarray(arr.astype(np.float32), mode="F")
                      .resize((w, h), Image.Resampling.BILINEAR))


def _luminance(rgb: np.ndarray) -> np.ndarray:
    return (rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)) / 255.0


def _material_maps(mat_rgb: np.ndarray, materials: list[dict[str, Any]],
                   shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Per-pixel roughness/metallic prior maps from the material-ID guide."""
    h, w = shape
    rough = np.full((h, w), 0.65, np.float32)
    metal = np.zeros((h, w), np.float32)
    if not materials:
        return rough, metal
    pal = np.asarray([m.get("color", [24, 26, 30]) for m in materials], np.int16)
    flat = mat_rgb.reshape(-1, 3).astype(np.int16)
    bg = np.array([24, 26, 30], np.int16)
    is_bg = np.all(flat == bg, axis=1)
    d = np.linalg.norm(flat[:, None, :] - pal[None, :, :], axis=2)
    idx = d.argmin(axis=1)
    idx[is_bg] = -1
    idx = idx.reshape(h, w)
    for i, mat in enumerate(materials):
        priors = mat.get("priors", {})
        sel = idx == i
        if sel.any():
            rough[sel] = float(priors.get("roughness", 0.65))
            metal[sel] = float(priors.get("metallic", 0.0))
    return rough, metal


def _screen_ao(depth: np.ndarray, mask: np.ndarray) -> np.ndarray:
    from scipy.ndimage import uniform_filter

    ao = np.ones(depth.shape, np.float32)
    if not mask.any():
        return ao
    d = depth.copy()
    vals = d[mask]
    lo, hi = float(vals.min()), float(vals.max())
    dn = np.where(mask, (d - lo) / max(hi - lo, 1e-9), 0.0)
    local = uniform_filter(np.where(mask, dn, 0.0), size=17)
    local_n = uniform_filter(mask.astype(np.float32), size=17)
    local = np.where(local_n > 0.01, local / np.maximum(local_n, 1e-6), 0.0)
    cav = np.clip((dn - local) * 2.2, 0.0, 1.0)
    ao = np.where(mask, np.clip(1.0 - cav, 0.1, 1.0), 1.0)
    return ao.astype(np.float32)


class DerivedPBRProvider(PBRProvider):
    name = "derived"
    paid = False

    def available(self) -> bool:
        return True

    def generate(self, req: PBRRequest) -> PBRResult:
        guides = req.guide_paths
        img_path = Path(req.image_path)
        if not img_path.exists():
            raise ProviderError(f"derived: source image missing for view {req.view}", provider=self.name)
        base = _load_rgb(img_path)
        h, w = base.shape[:2]

        # Guides are rendered at clay resolution while generated images can be
        # larger (1024 vs 512) — resample every guide to the image resolution
        # so all PBR channels share the generated image's coordinate space.
        shape = (h, w)
        mask_path = guides.get("mask")
        mask = (_fit_gray(_load_gray(mask_path), shape) > 127
                if mask_path and Path(mask_path).exists()
                else np.ones((h, w), bool))

        depth_path = guides.get("depth")
        depth = (_fit_depth(_load_depth(depth_path), shape)
                 if depth_path and Path(depth_path).exists()
                 else np.zeros((h, w), np.float32))

        normal_path = guides.get("normal")
        normal = (_fit_rgb(_load_rgb(normal_path), shape)
                  if normal_path and Path(normal_path).exists()
                  else np.full((h, w, 3), 127, np.uint8))

        mat_path = guides.get("material_id")
        mat_rgb = (_fit_gray(_load_rgb(mat_path), shape)
                   if mat_path and Path(mat_path).exists()
                   else np.full((h, w, 3), 24, np.uint8))

        rough, metal = _material_maps(mat_rgb, req.materials, (h, w))
        lum = _luminance(base)
        if mask.any():
            lum_mean = float(lum[mask].mean())
        else:
            lum_mean = float(lum.mean())
        # deterministic luminance modulation around the material prior
        rough = np.clip(rough + 0.12 * (lum - lum_mean), 0.05, 0.98).astype(np.float32)

        ao = _screen_ao(depth, mask)

        height = np.zeros((h, w), np.float32)
        if mask.any():
            vals = depth[mask]
            lo, hi = float(vals.min()), float(vals.max())
            dn = np.where(mask, (depth - lo) / max(hi - lo, 1e-9), 0.0)
            height = np.where(mask, 1.0 - dn, 0.0).astype(np.float32)

        gy, gx = np.gradient(lum)
        grad = np.sqrt(gx * gx + gy * gy)
        uncertainty = np.clip(grad / (grad[mask].mean() * 3 + 1e-6) if mask.any() else grad, 0, 1)
        uncertainty = uncertainty.astype(np.float32)

        channels = {
            "basecolor": base,
            "roughness": rough,
            "metallic": metal,
            "normal": normal,
            "ao": ao,
            "height": height,
            "uncertainty": uncertainty,
        }
        prov = {
            "provider": self.name,
            "ai": False,
            "paid": False,
            "cost_usd": 0.0,
            "at": now_iso(),
            "channels": {
                "basecolor": "art",
                "roughness": "derived",
                "metallic": "derived",
                "normal": "geometry",
                "ao": "derived",
                "height": "derived",
                "uncertainty": "derived",
            },
        }
        return PBRResult(channels=channels, provenance=prov, paid=False, cost_usd=0.0)
