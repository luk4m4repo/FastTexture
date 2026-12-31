"""Optional Blender-based conversion for FBX/GLTF meshes.

Conversion only runs when explicitly configured: ``FASTTEXTURE_BLENDER``
must point at a Blender executable.  Uses a fixed headless invocation with
an argument array, a timeout and a controlled environment (no shell).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.errors import ValidationError

ENV_BLENDER = "FASTTEXTURE_BLENDER"
CONVERT_TIMEOUT = 180  # seconds

# Fixed script: exports the given file to OBJ with UVs.  Written to a temp
# file at runtime; arguments are passed positionally (never interpolated
# into shell text).
_SCRIPT = """
import sys
import bpy
src, dst = sys.argv[-2], sys.argv[-1]
bpy.ops.wm.read_factory_settings(use_empty=True)
ext = src.lower().rsplit(".", 1)[-1]
if ext == "fbx":
    bpy.ops.import_fbx(filepath=src)
elif ext in ("glb", "gltf"):
    bpy.ops.import_scene.gltf(filepath=src)
else:
    raise SystemExit("unsupported: " + ext)
bpy.ops.export_scene.obj(filepath=dst, path_mode="COPY", use_materials=True,
                         export_uv=True, export_normals=True)
"""


def blender_available() -> bool:
    configured = os.environ.get(ENV_BLENDER, "").strip()
    if not configured:
        return False
    return bool(shutil.which(configured) or Path(configured).exists())


def maybe_convert(src: Path, out_dir: Path) -> Path:
    """Convert *src* to OBJ via Blender when configured; else raise."""
    if not blender_available():
        raise ValidationError(
            f"{src.suffix} meshes need Blender conversion — set {ENV_BLENDER} to your "
            "Blender executable (conversion only runs when explicitly configured)"
        )
    blender = os.environ[ENV_BLENDER].strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / (src.stem + "_converted.obj")
    if dst.exists():
        return dst
    with tempfile.TemporaryDirectory(prefix="fasttexture_blender_") as tmp:
        script = Path(tmp) / "convert.py"
        script.write_text(_SCRIPT, encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
               "HOME": os.environ.get("HOME", tmp), "BLENDER_USER_SCRIPTS": ""}
        try:
            proc = subprocess.run(
                [blender, "--background", "--factory-startup", "--python", str(script),
                 "--", str(src), str(dst)],
                capture_output=True, text=True, timeout=CONVERT_TIMEOUT, env=env,
                cwd=tmp, shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValidationError("Blender conversion timed out") from exc
        except OSError as exc:
            raise ValidationError(f"could not run Blender: {exc}") from exc
    if proc.returncode != 0 or not dst.exists():
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        raise ValidationError("Blender conversion failed: " + " | ".join(tail))
    return dst
