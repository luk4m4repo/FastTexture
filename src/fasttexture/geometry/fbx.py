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
from collections.abc import Callable
from pathlib import Path
from threading import Thread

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
suffix = src.lower().rsplit(".", 1)[-1]
print(f"Blender: importing {suffix.upper()}: {src.rsplit(chr(92), 1)[-1].rsplit(chr(47), 1)[-1]}", flush=True)
if suffix == "fbx":
    if hasattr(bpy.ops.wm, "fbx_import") and callable(bpy.ops.wm.fbx_import):
        bpy.ops.wm.fbx_import(filepath=src)
    else:
        bpy.ops.import_scene.fbx(filepath=src)
elif suffix in ("glb", "gltf"):
    if hasattr(bpy.ops.wm, "gltf_import") and callable(bpy.ops.wm.gltf_import):
        bpy.ops.wm.gltf_import(filepath=src)
    else:
        bpy.ops.import_scene.gltf(filepath=src)
else:
    raise SystemExit("unsupported: " + suffix)
meshes = [obj for obj in bpy.data.objects if obj.type == "MESH"]
if not meshes:
    raise SystemExit("no mesh objects found in input file (is the FBX empty or corrupted?)")
verts = sum(len(obj.data.vertices) for obj in meshes)
uvs = sum(len(obj.data.uv_layers) for obj in meshes)
print(f"Blender: imported {len(meshes)} mesh object(s), {verts} vertices, {uvs} UV layer(s)", flush=True)
print("Blender: exporting OBJ with UVs and normals", flush=True)
if hasattr(bpy.ops.wm, "obj_export") and callable(bpy.ops.wm.obj_export):
    bpy.ops.wm.obj_export(filepath=dst, export_uv=True, export_normals=True,
                          export_materials=True, path_mode="COPY")
else:
    bpy.ops.export_scene.obj(filepath=dst, path_mode="COPY", use_materials=True,
                             export_uv=True, export_normals=True)
print("Blender: export complete", flush=True)
"""


def blender_available() -> bool:
    configured = os.environ.get(ENV_BLENDER, "").strip()
    if not configured:
        return False
    return bool(shutil.which(configured) or Path(configured).exists())


def maybe_convert(src: Path, out_dir: Path,
                   progress: Callable[[str], None] | None = None) -> Path:
    """Convert *src* to OBJ via Blender when configured; else raise.

    Blender runs headless with a fixed argument array and timeout. Its stage
    lines are streamed to *progress* (used for live run logs).
    """
    if not blender_available():
        raise ValidationError(
            f"{src.suffix} meshes need Blender conversion — set {ENV_BLENDER} to your "
            "Blender executable (conversion only runs when explicitly configured)"
        )
    blender = os.environ[ENV_BLENDER].strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / (src.stem + "_converted.obj")
    if dst.exists():
        if progress:
            progress(f"Blender: reusing or updating converted mesh {dst.name}…")
        return dst

    def emit(message: str) -> None:
        if progress:
            try:
                progress(message[:240])
            except Exception:
                pass

    with tempfile.TemporaryDirectory(prefix="fasttexture_blender_") as tmp:
        script = Path(tmp) / "convert.py"
        script.write_text(_SCRIPT, encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
               "HOME": os.environ.get("HOME", tmp), "BLENDER_USER_SCRIPTS": ""}
        emit(f"Blender: starting conversion of {src.name} (timeout {CONVERT_TIMEOUT}s)…")
        try:
            proc = subprocess.Popen(
                [blender, "--background", "--factory-startup", "--python", str(script),
                 "--", str(src), str(dst)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", bufsize=1, env=env,
                cwd=tmp, shell=False,
            )
        except OSError as exc:
            raise ValidationError(f"could not run Blender: {exc}") from exc

        lines: list[str] = []

        def _reader() -> None:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                lines.append(line)
                if len(lines) > 200:
                    del lines[:100]
                if line.startswith("Blender:") or "Error" in line or "Traceback" in line:
                    emit(line)

        reader = Thread(target=_reader, daemon=True)
        reader.start()
        try:
            proc.wait(timeout=CONVERT_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait()
            raise ValidationError("Blender conversion timed out") from exc
        reader.join(timeout=2)

    if proc.returncode != 0 or not dst.exists():
        tail = lines[-4:]
        raise ValidationError("Blender conversion failed: " + " | ".join(tail))
    emit(f"Blender: converted mesh written ({dst.stat().st_size / (1024 * 1024):.1f} MB)")
    return dst
