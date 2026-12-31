"""Orthographic camera planning: 6 or 10 shared-scale clay views.

Axes: X = right, Y = depth, Z = up (Z-up).  All views share one ortho half
extent so the silhouettes are directly comparable across views.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from ..core.workspace import atomic_write_json
from .mesh import Mesh

_VIEWS_6 = [
    ("front", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    ("back", (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    ("right", (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    ("left", (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    ("top", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    ("bottom", (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
]

_DIAG = 1.0 / math.sqrt(2.0)
_VIEWS_DIAGONALS = [
    ("front_left", (-_DIAG, -_DIAG, 0.0), (0.0, 0.0, 1.0)),
    ("front_right", (_DIAG, -_DIAG, 0.0), (0.0, 0.0, 1.0)),
    ("back_left", (-_DIAG, _DIAG, 0.0), (0.0, 0.0, 1.0)),
    ("back_right", (_DIAG, _DIAG, 0.0), (0.0, 0.0, 1.0)),
]


def view_names(count: int) -> list[str]:
    if count <= 6:
        return [n for n, _, _ in _VIEWS_6]
    return [n for n, _, _ in _VIEWS_6 + _VIEWS_DIAGONALS]


def camera_set(mesh: Mesh, count: int = 10) -> list[dict[str, Any]]:
    """Build the camera list with a shared ortho scale fitted to the mesh."""
    specs = _VIEWS_6 + (_VIEWS_DIAGONALS if count > 6 else [])
    center = (mesh.bounds()[:3] + mesh.bounds()[3:]) * 0.5
    rel = mesh.verts - center

    # Shared half extent: max projected extent over every camera, plus margin.
    # Must not be floored at 1.0: meshes modelled in metres (or centimetres)
    # would otherwise occupy only a few pixels of the 512px clay view.
    half = 0.0
    for _, eye, up in specs:
        eye_v = np.asarray(eye, np.float64)
        eye_v /= np.linalg.norm(eye_v)
        up_v = np.asarray(up, np.float64)
        right = np.cross(eye_v, up_v)  # camera looks along -eye (towards origin)
        right /= max(np.linalg.norm(right), 1e-9)
        cam_up = np.cross(right, eye_v)
        px = np.abs(rel @ right)
        py = np.abs(rel @ cam_up)
        half = max(half, float(max(px.max(), py.max())))
    half = max(half, 1e-6) * 1.06

    cameras = []
    for name, eye, up in specs:
        eye_v = np.asarray(eye, np.float64)
        eye_v /= np.linalg.norm(eye_v)
        up_v = np.asarray(up, np.float64)
        right = np.cross(eye_v, up_v)
        right /= max(np.linalg.norm(right), 1e-9)
        cam_up = np.cross(right, eye_v)
        forward = -eye_v  # camera looks towards the origin
        cameras.append({
            "name": name,
            "eye_dir": [round(float(x), 6) for x in eye_v],
            "forward": [round(float(x), 6) for x in forward],
            "right": [round(float(x), 6) for x in right],
            "up": [round(float(x), 6) for x in cam_up],
            "center": [round(float(x), 6) for x in center],
            "ortho_half": round(half, 6),
            "projection": "orthographic",
        })
    return cameras


def camera_frame(cam: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]:
    """Return (right, up, forward, center, half) as numpy arrays."""
    right = np.asarray(cam["right"], np.float64)
    up = np.asarray(cam["up"], np.float64)
    forward = np.asarray(cam["forward"], np.float64)
    center = np.asarray(cam["center"], np.float64)
    return right, up, forward, center, float(cam["ortho_half"])


def project(points: np.ndarray, cam: dict[str, Any], resolution: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project world points → pixel (x, y) and depth (smaller = closer)."""
    right, up, forward, center, half = camera_frame(cam)
    rel = points.astype(np.float64) - center
    scale = resolution / (2.0 * half)
    x = (rel @ right) * scale + resolution * 0.5
    y = resolution * 0.5 - (rel @ up) * scale
    depth = rel @ forward
    return x.astype(np.float32), y.astype(np.float32), depth.astype(np.float32)


def save_cameras(path: str | Path, cameras: list[dict[str, Any]], resolution: int) -> None:
    atomic_write_json(path, {"projection": "orthographic", "resolution": resolution, "cameras": cameras})


def load_cameras(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["cameras"]


def add_repair_cameras(cameras: list[dict[str, Any]], proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Append proposed repair cameras (same scale, direction from proposal)."""
    out = list(cameras)
    half = cameras[0]["ortho_half"] if cameras else 1.0
    center = cameras[0].get("center", [0, 0, 0]) if cameras else [0, 0, 0]
    for prop in proposals:
        eye = np.asarray(prop["eye_dir"], np.float64)
        norm = np.linalg.norm(eye)
        if norm < 1e-9:
            continue
        eye /= norm
        up = np.asarray([0.0, 0.0, 1.0])
        if abs(float(np.dot(eye, up))) > 0.95:
            up = np.asarray([0.0, 1.0, 0.0])
        right = np.cross(eye, up)
        right /= max(np.linalg.norm(right), 1e-9)
        cam_up = np.cross(right, eye)
        out.append({
            "name": prop["name"],
            "eye_dir": [round(float(x), 6) for x in eye],
            "forward": [round(float(-x), 6) for x in eye],
            "right": [round(float(x), 6) for x in right],
            "up": [round(float(x), 6) for x in cam_up],
            "center": list(center),
            "ortho_half": half,
            "projection": "orthographic",
            "repair": True,
        })
    return out
