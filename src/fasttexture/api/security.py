"""API security helpers: mutation token, workspace jailing, upload limits."""
from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from ..core.errors import PathJailError, sanitize
from ..core.workspace import safe_join, sanitize_filename

TOKEN_ENV_VAR = "FASTTEXTURE_API_TOKEN"

MAX_UPLOAD_BYTES = 64 * 1024 * 1024       # per file
MAX_UPLOAD_FILES = 32                     # per request
ALLOWED_UPLOAD_EXT = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".obj", ".mtl", ".glb", ".gltf", ".fbx",
}


def expected_token() -> str:
    return os.environ.get(TOKEN_ENV_VAR, "")


def check_token(request: Request) -> None:
    """Require a matching token for state-changing requests when configured."""
    token = expected_token()
    if not token:
        return                                   # loopback default: open locally
    provided = request.headers.get("X-FastTexture-Token", "")
    if not provided:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            provided = auth[7:]
    if not hmac.compare_digest(provided, token):
        raise HTTPException(status_code=401, detail="missing or invalid API token")


def jail(workspace: Path, *parts: str) -> Path:
    """Resolve a workspace-relative path or raise 404/400."""
    try:
        return safe_join(workspace, *parts)
    except PathJailError as exc:
        raise HTTPException(status_code=404, detail=sanitize(exc.message)) from exc


def relative(workspace: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(workspace.resolve()).as_posix()
    except ValueError:
        raise HTTPException(status_code=404, detail="path outside workspace") from None


def validate_upload_name(name: str) -> str:
    clean = sanitize_filename(name, "upload")
    ext = Path(clean).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXT:
        raise HTTPException(status_code=415,
                            detail=f"unsupported file type {ext or '(none)'}; "
                                   f"allowed: {', '.join(sorted(ALLOWED_UPLOAD_EXT))}")
    return clean


def upload_dir(workspace: Path) -> Path:
    d = workspace / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def summarize_doc(doc: Any) -> dict[str, Any]:
    """Compact run summary for the dashboard (no heavy artifacts)."""
    thumb = None
    for v in doc.views:
        if v.generated:
            thumb = v.generated
            break
    if thumb is None:
        for v in doc.views:
            if v.clay:
                thumb = v.clay
                break
    return {
        # `run_id`/`state` are the on-disk names; `id`/`status` are the
        # equivalent UI contract aliases, kept deliberately in sync.
        "id": doc.run_id,
        "run_id": doc.run_id,
        "status": doc.state.value,
        "state": doc.state.value,
        "name": doc.name,
        "provider": doc.settings.provider.value,
        "pbr_provider": doc.settings.pbr_provider.value,
        "created_at": doc.created_at,
        "updated_at": doc.updated_at,
        "next_action": doc.next_action,
        "thumbnail": thumb,
        "views_count": len(doc.views),
        "accepted": sum(1 for v in doc.views if v.status.value == "accepted"),
        "budget": {
            "paid_calls": doc.budget.paid_calls,
            "max_paid_calls": doc.budget.max_paid_calls,
            "cost_usd": doc.budget.cost_usd,
            "max_cost_usd": doc.budget.max_cost_usd,
        },
        "error": (doc.errors[-1]["message"] if doc.errors else None),
    }


def serialize_run_doc(doc: Any, run_root: Path) -> dict[str, Any]:
    """Serialize a run for the web workbench without changing run.json on disk.

    The store uses Pythonic names (run_id/state/clay/generated/bakes). The UI
    additionally receives the documented aliases and the latest bake atlas, so
    it never has to infer pipeline structure.
    """
    data = doc.model_dump(mode="json")
    data["id"] = doc.run_id
    data["status"] = doc.state.value
    data["provider"] = doc.settings.provider.value
    data["pbr_provider"] = doc.settings.pbr_provider.value
    data["seed"] = doc.settings.seed
    data["references"] = list(doc.refs)
    data["art_direction"] = ""
    art = run_root / doc.art_direction_path
    if art.is_file():
        data["art_direction"] = art.read_text(encoding="utf-8")

    views = []
    for v in doc.views:
        item = v.model_dump(mode="json")
        item["id"] = v.name
        item["clay_path"] = v.clay
        item["generated_path"] = v.generated
        views.append(item)
    data["views"] = views

    versions = []
    for b in doc.bakes:
        versions.append({
            "id": f"v{b.version}",
            "version": b.version,
            "label": f"Bake v{b.version}",
            "created_at": b.at,
            "glb_path": b.preview_glb,
            "maps": dict(b.maps),
            "recipe": b.recipe,
            "stats": dict(b.stats),
        })
    data["bake_versions"] = versions
    latest = next((b for b in reversed(doc.bakes) if b.version == doc.latest_bake), None)
    if latest is None and doc.bakes:
        latest = doc.bakes[-1]
    data["atlas"] = dict(latest.maps) if latest else {}
    if latest and not data.get("latest_preview_glb"):
        data["latest_preview_glb"] = latest.preview_glb
    if not data.get("latest_preview_glb"):
        # Early clay mesh preview written during geometry prep.
        mesh_preview = run_root / "preview" / "mesh.glb"
        if mesh_preview.is_file():
            data["latest_preview_glb"] = "preview/mesh.glb"

    coverage = (doc.coverage.model_dump(mode="json") if doc.coverage else {})
    if doc.coverage:
        coverage["percent"] = doc.coverage.observed_frac
    if latest:
        heat = run_root / "bake" / f"v{latest.version}" / "coverage.png"
        if heat.is_file():
            coverage["image"] = heat.relative_to(run_root).as_posix()
    data["coverage"] = coverage

    manifest = run_root / "package" / "manifest.md"
    data["manifest"] = manifest.read_text(encoding="utf-8") if manifest.is_file() else None
    return data
