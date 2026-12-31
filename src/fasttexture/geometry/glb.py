"""Minimal GLB (glTF 2.0 binary) writer.

Used when ``trimesh`` is unavailable; produces a single-node, single-material
mesh with embedded PNG textures (BaseColor sRGB, packed metallic-roughness,
normal, occlusion).  No external dependencies.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np

GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942


def pack_metallic_roughness(roughness: np.ndarray, metallic: np.ndarray) -> np.ndarray:
    """glTF MR packing: R=AO(unused here), G=roughness, B=metallic."""
    r = roughness.astype(np.float32)
    m = metallic.astype(np.float32)
    out = np.zeros(r.shape[:2] + (3,), dtype=np.uint8)
    out[..., 0] = 255
    out[..., 1] = np.clip(r * 255.0 + 0.5, 0, 255).astype(np.uint8)
    out[..., 2] = np.clip(m * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return out


def write_glb(
    path: str | Path,
    *,
    positions: np.ndarray,
    normals: np.ndarray,
    uvs: np.ndarray,
    indices: np.ndarray,
    base_color_png: bytes,
    metallic_roughness_png: bytes,
    normal_png: bytes | None = None,
    occlusion_png: bytes | None = None,
    name: str = "fasttexture_preview",
    double_sided: bool = True,
) -> None:
    positions = np.asarray(positions, dtype=np.float32)
    normals = np.asarray(normals, dtype=np.float32)
    uvs = np.asarray(uvs, dtype=np.float32)
    indices = np.asarray(indices, dtype=np.uint32)

    bin_chunks: list[bytes] = []
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    offset = 0

    def add_view(data: bytes, target: int | None = None) -> int:
        nonlocal offset
        pad = (-offset) % 4
        if pad:
            bin_chunks.append(b"\x00" * pad)
            offset += pad
        view: dict[str, Any] = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
        if target:
            view["target"] = target
        buffer_views.append(view)
        bin_chunks.append(data)
        offset += len(data)
        return len(buffer_views) - 1

    pos_view = add_view(positions.tobytes(), 34962)
    nrm_view = add_view(normals.tobytes(), 34962)
    uv_view = add_view(uvs.tobytes(), 34962)
    idx_view = add_view(indices.tobytes(), 34963)

    accessors.append({
        "bufferView": pos_view, "componentType": 5126, "count": len(positions),
        "type": "VEC3",
        "min": [float(x) for x in positions.min(axis=0)],
        "max": [float(x) for x in positions.max(axis=0)],
    })
    accessors.append({"bufferView": nrm_view, "componentType": 5126, "count": len(normals), "type": "VEC3"})
    accessors.append({"bufferView": uv_view, "componentType": 5126, "count": len(uvs), "type": "VEC2"})
    accessors.append({"bufferView": idx_view, "componentType": 5125, "count": int(indices.size), "type": "SCALAR"})

    images: list[dict[str, Any]] = []
    textures: list[dict[str, Any]] = []
    image_blobs = [("baseColor", base_color_png), ("metallicRoughness", metallic_roughness_png)]
    if normal_png:
        image_blobs.append(("normal", normal_png))
    if occlusion_png:
        image_blobs.append(("occlusion", occlusion_png))
    for img_name, blob in image_blobs:
        view = add_view(blob)
        images.append({"bufferView": view, "mimeType": "image/png", "name": img_name})
        textures.append({"source": len(images) - 1, "sampler": 0})

    pbr: dict[str, Any] = {
        "baseColorTexture": {"index": 0},
        "metallicRoughnessTexture": {"index": 1},
        "metallicFactor": 1.0,
        "roughnessFactor": 1.0,
    }
    material: dict[str, Any] = {"name": name, "pbrMetallicRoughness": pbr}
    if normal_png:
        material["normalTexture"] = {"index": 2}
    if occlusion_png:
        material["occlusionTexture"] = {"index": 3 if normal_png else 2}
    if double_sided:
        material["doubleSided"] = True

    gltf = {
        "asset": {"version": "2.0", "generator": "fasttexture"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": name}],
        "meshes": [{"name": name, "primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
            "indices": 3, "material": 0,
        }]}],
        "materials": [material],
        "textures": textures,
        "images": images,
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
        "buffers": [{"byteLength": 0}],  # patched below after bin is joined
        "bufferViews": buffer_views,
        "accessors": accessors,
    }

    bin_data = b"".join(bin_chunks)
    gltf["buffers"] = [{"byteLength": len(bin_data)}]

    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_pad = (-len(json_bytes)) % 4
    json_bytes += b" " * json_pad
    bin_pad = (-len(bin_data)) % 4
    bin_bytes = bin_data + b"\x00" * bin_pad

    total = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as fh:
        fh.write(struct.pack("<III", GLB_MAGIC, 2, total))
        fh.write(struct.pack("<II", len(json_bytes), CHUNK_JSON))
        fh.write(json_bytes)
        fh.write(struct.pack("<II", len(bin_bytes), CHUNK_BIN))
        fh.write(bin_bytes)


def glb_from_mesh_packet(
    mesh_packet: str | Path,
    out_path: str | Path,
    base_color_png: bytes,
    metallic_roughness_png: bytes,
    normal_png: bytes | None = None,
    occlusion_png: bytes | None = None,
    name: str = "fasttexture_preview",
) -> Path:
    """Build a preview GLB straight from a mesh packet NPZ."""
    data = np.load(mesh_packet, allow_pickle=True)
    verts = data["verts"].astype(np.float32)
    norms = data["norms"].astype(np.float32)
    # Mesh/OBJ UVs use a bottom-left origin; glTF textures use top-left, so V
    # must be flipped (the baked atlas is stored top-left like the PNG).
    uvs = data["uvs"].astype(np.float32).copy()
    uvs[:, 1] = 1.0 - uvs[:, 1]
    tris = data["tris"].astype(np.uint32).reshape(-1)
    write_glb(
        out_path,
        positions=verts, normals=norms, uvs=uvs, indices=tris,
        base_color_png=base_color_png,
        metallic_roughness_png=metallic_roughness_png,
        normal_png=normal_png, occlusion_png=occlusion_png, name=name,
    )
    return Path(out_path)
