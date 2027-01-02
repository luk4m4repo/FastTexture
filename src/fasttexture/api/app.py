"""FastAPI application — the exact API surface for the web UI.

Loopback-friendly (bind 127.0.0.1 by default), same-origin, optional
mutation token (``FASTTEXTURE_API_TOKEN``), workspace-jailed artifact
serving, upload limits, no arbitrary URL fetching and no code/shell
execution anywhere in this module.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .. import __version__
from ..action_runtime import active_action, finish_action, start_action
from ..core.errors import FastTextureError, sanitize
from ..core.events import event_count, read_events
from ..core.runstore import RunStore, list_runs
from ..core.workspace import ensure_workspace, run_dir, workspace_root
from ..pipeline.controller import RunController, create_run
from ..providers.registry import provider_status
from ..restart import request_restart, restart_supported, shutdown_requested
from ..settings_store import read_public_settings, update_settings
from .security import (
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_FILES,
    check_token,
    jail,
    relative,
    serialize_run_doc,
    summarize_doc,
    upload_dir,
    validate_upload_name,
)


# --------------------------------------------------------------------------- #
# request bodies (typed; extra fields rejected)
# --------------------------------------------------------------------------- #
class CreateRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    mesh_path: str | None = None
    reference_paths: list[str] = Field(default_factory=list)
    provider: str = "demo"
    art_direction: str = ""
    auto_approve: bool = False
    demo: bool = False
    demo_sample: str = "spaceship"
    views: int = 10
    view_names: list[str] | None = None
    seed: int = 0
    pbr_provider: str = "derived"


class ArtDirectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str | None = None
    pbr_provider: str | None = None
    pbr_maps: list[str] | None = None
    view_names: list[str] | None = None
    seed: int | None = None
    bake: dict[str, Any] | None = None
    max_paid_calls: int | None = Field(default=None, ge=0, le=500)


class ActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    view: str | None = None
    note: str | None = None
    locked: bool | None = None


class AppSettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blender_path: str | None = None
    opencode_api_key: str | None = None
    gemini_api_key: str | None = None
    fal_api_key: str | None = None
    openai_api_key: str | None = None
    openrouter_api_key: str | None = None
    custom_api_key: str | None = None
    custom_base_url: str | None = None
    custom_model: str | None = None
    custom_mode: str | None = None
    workspace_dir: str | None = None
    migrate_workspace: bool | None = None


# --------------------------------------------------------------------------- #
# app
# --------------------------------------------------------------------------- #
_INSTANCE_ID = uuid.uuid4().hex[:12]


def create_app() -> FastAPI:
    app = FastAPI(title="FastTexture", version=__version__,
                  docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.exception_handler(FastTextureError)
    async def _ft_error(request: Request, exc: FastTextureError):
        from ..core.errors import PathJailError

        if isinstance(exc, PathJailError):
            code = 404
        elif "not allowed" in exc.message or "budget" in exc.message:
            code = 409
        else:
            code = 400
        return JSONResponse(status_code=code,
                            content={"error": sanitize(exc.message),
                                     "type": type(exc).__name__})

    # ------------------------------------------------------------------ #
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "service": "fasttexture",
                "instance_id": _INSTANCE_ID}

    @app.get("/api/providers/catalog")
    async def get_providers_catalog() -> dict[str, Any]:
        from ..providers.registry import provider_catalog

        return provider_catalog()

    @app.get("/api/views/catalog")
    async def get_view_catalog() -> dict[str, Any]:
        from ..geometry.cameras import MIN_VIEWS, RECOMMENDED_VIEWS, VIEW_CATALOG

        return {
            "views": [dict(v) for v in VIEW_CATALOG],
            "recommended": list(RECOMMENDED_VIEWS),
            "min_views": MIN_VIEWS,
        }

    @app.get("/api/providers/status")
    async def providers_status() -> dict[str, Any]:
        """Booleans only — secrets never leave the server."""
        return provider_status()

    @app.get("/api/settings")
    async def get_app_settings() -> dict[str, Any]:
        return read_public_settings()

    @app.put("/api/settings", dependencies=[Depends(check_token)])
    async def put_app_settings(body: AppSettingsBody) -> dict[str, Any]:
        payload = body.model_dump(exclude_unset=True)
        try:
            result = update_settings(payload)
        except FastTextureError as exc:
            raise HTTPException(status_code=400, detail=sanitize(exc.message)) from exc
        result["updated"] = sorted(payload.keys())
        return result

    @app.post("/api/admin/restart", dependencies=[Depends(check_token)])
    async def post_restart() -> dict[str, Any]:
        if not restart_supported():
            raise HTTPException(status_code=409, detail="restart is available when launched with `fasttexture ui`")
        if not request_restart():
            raise HTTPException(status_code=409, detail="restart could not be scheduled")
        return {"restarting": True, "message": "FastTexture is restarting on the same host and port."}

    @app.get("/api/runs")
    async def get_runs() -> list[dict[str, Any]]:
        ws = ensure_workspace()
        out = []
        for rid in list_runs(ws):
            try:
                doc = RunStore(rid, ws).load()
                out.append(summarize_doc(doc))
            except FastTextureError:
                continue
        return out

    # ---- uploads -------------------------------------------------------- #
    @app.post("/api/uploads", dependencies=[Depends(check_token)])
    async def post_uploads(files: list[UploadFile] = File(...)) -> dict[str, Any]:
        ws = ensure_workspace()
        if len(files) > MAX_UPLOAD_FILES:
            raise HTTPException(status_code=413, detail="too many files")
        dest_dir = upload_dir(ws)
        saved: list[dict[str, Any]] = []
        for f in files:
            clean = validate_upload_name(f.filename or "upload")
            target = dest_dir / clean
            n = 1
            while target.exists():
                stem, dot, ext = clean.rpartition(".")
                target = dest_dir / f"{stem}_{n}.{ext}" if dot else dest_dir / f"{clean}_{n}"
                n += 1
            size = 0
            try:
                with open(target, "wb") as out:
                    while True:
                        chunk = await f.read(1 << 20)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise HTTPException(status_code=413,
                                                detail=f"{clean}: exceeds "
                                                       f"{MAX_UPLOAD_BYTES // (1 << 20)} MB limit")
                        out.write(chunk)
            except HTTPException:
                target.unlink(missing_ok=True)
                raise
            saved.append({
                "name": target.name,
                "path": relative(ws, target),
                "size": size,
                "kind": target.suffix.lower().lstrip("."),
            })
        return {"files": saved}

    # ---- runs ----------------------------------------------------------- #
    @app.post("/api/runs", dependencies=[Depends(check_token)])
    async def post_runs(body: CreateRunBody) -> dict[str, Any]:
        ws = ensure_workspace()
        if body.demo:
            if body.provider not in ("demo", ""):
                raise HTTPException(status_code=400, detail="demo runs require provider='demo'")
            run_id = create_run(
                ws, name=body.name or "demo_sample", demo=True,
                sample=body.demo_sample or "spaceship",
                provider="demo", auto_approve=True, art_direction=body.art_direction,
                views=body.views if body.views in (6, 10) else 10, seed=body.seed,
                pbr_provider="derived", view_names=body.view_names,
            )
        else:
            if not body.mesh_path:
                raise HTTPException(status_code=400, detail="mesh_path is required")
            if Path(body.mesh_path).is_absolute():
                raise HTTPException(status_code=400,
                                    detail="mesh_path must be workspace-relative "
                                           "(upload it first)")
            # references must also be workspace-relative (no arbitrary paths)
            for ref in body.reference_paths:
                if Path(ref).is_absolute():
                    raise HTTPException(status_code=400,
                                        detail="reference_paths must be workspace-relative")
            try:
                run_id = create_run(
                    ws, name=body.name or "asset", mesh_path=body.mesh_path,
                    reference_paths=body.reference_paths, provider=body.provider,
                    art_direction=body.art_direction, auto_approve=body.auto_approve,
                    views=body.views if body.views in (6, 10) else 10, seed=body.seed,
                    pbr_provider=body.pbr_provider, view_names=body.view_names,
                )
            except FastTextureError as exc:
                raise HTTPException(status_code=400, detail=sanitize(exc.message)) from exc
        doc = RunStore(run_id, ws).load()
        result = serialize_run_doc(doc, RunStore(run_id, ws).dir)
        result["summary"] = summarize_doc(doc)
        return result

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str) -> dict[str, Any]:
        store = _store(run_id)
        doc = store.load()
        data = serialize_run_doc(doc, store.dir)
        active = active_action(run_id)
        data["active_action"] = active["action"] if active else None
        data["active_action_started_at"] = active["started_at"] if active else None
        data["active_action_events_after"] = active["after"] if active else None
        run_md = store.dir / "RUN.md"
        data["run_md"] = run_md.read_text(encoding="utf-8") if run_md.exists() else ""
        return data

    @app.delete("/api/runs/{run_id}", dependencies=[Depends(check_token)])
    async def delete_run(run_id: str) -> dict[str, Any]:
        import shutil

        root = run_dir(run_id)
        if not root.is_dir():
            raise HTTPException(status_code=404, detail="run not found")
        if root.is_symlink():
            raise HTTPException(status_code=400, detail="refusing to delete a symlinked run")
        active = active_action(run_id)
        if active:
            raise HTTPException(
                status_code=409,
                detail=f"action still running on this run ({active.get('action', 'busy')}); wait for it to finish",
            )
        runs_root = (workspace_root() / "runs").resolve()
        try:
            root.resolve().relative_to(runs_root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid run path") from exc
        try:
            shutil.rmtree(root)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"could not delete run: {sanitize(str(exc))}") from exc
        inbox = workspace_root() / "inbox" / run_id
        try:
            if inbox.is_dir() and not inbox.is_symlink():
                shutil.rmtree(inbox, ignore_errors=True)
        except OSError:
            pass
        return {"deleted": run_id}

    @app.post("/api/runs/{run_id}/mesh", dependencies=[Depends(check_token)])
    async def post_replace_mesh(run_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        store = _store(run_id)
        if active_action(run_id):
            raise HTTPException(status_code=409,
                                detail="action still running on this run; wait before replacing the mesh")
        clean = validate_upload_name(file.filename or "mesh.obj")
        ext = Path(clean).suffix.lower()
        if ext not in {".obj", ".fbx", ".glb", ".gltf", ".stl", ".ply",
                       ".usd", ".usda", ".usdc", ".usdz"}:
            raise HTTPException(
                status_code=400,
                detail="mesh must be .obj, .fbx, .glb, .gltf, .stl, .ply or .usd/.usda/.usdc/.usdz")
        dest = store.dir / "inputs" / clean
        dest.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        try:
            with open(dest, "wb") as out:
                while True:
                    chunk = await file.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413,
                                            detail=f"{clean}: exceeds {MAX_UPLOAD_BYTES // (1 << 20)} MB limit")
                    out.write(chunk)
            if size == 0:
                raise HTTPException(status_code=400, detail="empty mesh file")
            ctrl = _controller(run_id)
            ctrl.replace_mesh(dest.relative_to(store.dir).as_posix())
        except FastTextureError as exc:
            raise HTTPException(status_code=400, detail=sanitize(exc.message)) from exc
        data = serialize_run_doc(store.load(), store.dir)
        data["message"] = "mesh replaced — downstream stages cleared"
        return data

    @app.get("/api/runs/{run_id}/gallery")
    async def get_gallery(run_id: str) -> dict[str, Any]:
        from ..core.gallery import build_gallery

        store = _store(run_id)
        return build_gallery(store.dir, store.load())

    @app.put("/api/runs/{run_id}/art_direction", dependencies=[Depends(check_token)])
    async def put_art_direction(run_id: str, body: ArtDirectionBody) -> dict[str, Any]:
        ctrl = _controller(run_id)
        return ctrl.put_art_direction(body.text)

    @app.post("/api/runs/{run_id}/settings", dependencies=[Depends(check_token)])
    async def post_settings(run_id: str, body: SettingsBody) -> dict[str, Any]:
        ctrl = _controller(run_id)
        payload = body.model_dump(exclude_none=True)
        if not payload:
            raise HTTPException(status_code=400, detail="no settings provided")
        try:
            return ctrl.update_settings(payload)
        except FastTextureError as exc:
            raise HTTPException(status_code=400, detail=sanitize(exc.message)) from exc

    @app.post("/api/runs/{run_id}/action", dependencies=[Depends(check_token)])
    async def post_action(run_id: str, body: ActionBody) -> dict[str, Any]:
        ctrl = _controller(run_id)
        label = f"{body.action} · {body.view}" if body.view else body.action
        try:
            after = event_count(ctrl.dir)
        except Exception:
            after = 0
        if not start_action(run_id, label, after=after):
            existing = active_action(run_id) or {}
            raise HTTPException(
                status_code=409,
                detail=f"action already running on this run: {existing.get('action', 'busy')}. "
                       "Wait for it to finish; progress is streaming in the live activity bar.",
            )
        try:
            # Long stages (Blender conversion, geometry prep, image/PBR/bake)
            # must not block the event loop, otherwise SSE progress cannot stream.
            return await asyncio.to_thread(
                ctrl.action, body.action, view=body.view, note=body.note, locked=body.locked
            )
        except FastTextureError as exc:
            code = 409 if "not allowed" in exc.message else 400
            raise HTTPException(status_code=code, detail=sanitize(exc.message)) from exc
        finally:
            finish_action(run_id)

    # ---- SSE ------------------------------------------------------------ #
    @app.get("/api/runs/{run_id}/events")
    async def get_events(run_id: str, request: Request, after: int = 0) -> StreamingResponse:
        store = _store(run_id)

        async def gen():
            pos = after
            # small heartbeat text so proxies keep the stream open
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected() or shutdown_requested():
                    break
                batch = read_events(store.dir, after=pos)
                if batch:
                    for idx, ev in batch:
                        pos = idx
                        yield f"data: {json.dumps(ev, default=str)}\n\n"
                else:
                    await asyncio.sleep(0.4)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                headers={"Cache-Control": "no-cache",
                                         "X-Accel-Buffering": "no"})

    # ---- web jobs -------------------------------------------------------- #
    @app.get("/api/runs/{run_id}/web_jobs")
    async def get_web_jobs(run_id: str) -> dict[str, Any]:
        from ..pipeline.webjobs import jobs_status

        store = _store(run_id)
        doc = store.load()
        return {"jobs": jobs_status(store, doc),
                "inbox": str((workspace_root() / "inbox" / run_id).name),
                "paid_calls_possible": False}

    # ---- artifacts ------------------------------------------------------- #
    # Artifacts are MUTABLE: bakes/GLBs/previews are overwritten in place when a
    # run is regenerated. Never let the browser cache them heuristically.
    _no_store = {"Cache-Control": "no-store, max-age=0"}

    @app.get("/api/artifacts/{run_id}/{path:path}")
    async def get_artifact(run_id: str, path: str) -> FileResponse:
        root = run_dir(run_id)          # validates run id
        if not root.exists():
            raise HTTPException(status_code=404, detail="run not found")
        target = jail(root, path)       # raises 404 on traversal attempts
        if not target.is_file():
            raise HTTPException(status_code=404, detail="artifact not found")
        return FileResponse(target, headers=_no_store)

    # ---- share ----------------------------------------------------------- #
    @app.get("/api/runs/{run_id}/share")
    async def get_share(run_id: str) -> dict[str, Any]:
        store = _store(run_id)
        doc = store.load()
        share_index = store.dir / "share" / "index.html"
        if not share_index.exists():
            try:
                ctrl = RunController(run_id)
                ctrl.action("share")
                doc = store.load()
            except FastTextureError as exc:
                raise HTTPException(status_code=409, detail=sanitize(exc.message)) from exc
        rel = (doc.share or {}).get("path") or f"share/{run_id}"
        return {"path": rel, "url": f"/share/{run_id}/",
                "exists": (store.dir / "share" / "index.html").exists()}

    # ------------------------------------------------------------------ #
    # static: share pages, then the built UI (if present), then a landing
    # ------------------------------------------------------------------ #
    @app.get("/share/{run_id}/", response_class=HTMLResponse)
    @app.get("/share/{run_id}", response_class=HTMLResponse)
    async def share_page(run_id: str) -> FileResponse:
        root = run_dir(run_id)
        index = root / "share" / "index.html"
        if not index.exists():
            raise HTTPException(status_code=404, detail="share bundle not exported")
        return FileResponse(index, headers={"Cache-Control": "no-store, max-age=0"})

    @app.get("/share/{run_id}/{path:path}")
    async def share_asset(run_id: str, path: str) -> FileResponse:
        root = run_dir(run_id) / "share"
        target = jail(root, path)
        if not target.is_file():
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(target, headers={"Cache-Control": "no-store, max-age=0"})

    ui_dist = Path(__file__).resolve().parent.parent.parent.parent / "ui" / "dist"
    if ui_dist.is_dir():
        app.mount("/", StaticFiles(directory=str(ui_dist), html=True), name="ui")
    else:
        @app.get("/", response_class=HTMLResponse, include_in_schema=False)
        async def landing() -> str:
            return _LANDING_HTML

    return app


# --------------------------------------------------------------------------- #
def _store(run_id: str) -> RunStore:
    try:
        store = RunStore(run_id)
        if not store.exists():
            raise HTTPException(status_code=404, detail="run not found")
        return store
    except FastTextureError as exc:
        raise HTTPException(status_code=404, detail=sanitize(exc.message)) from exc


def _controller(run_id: str) -> RunController:
    _store(run_id)   # validates existence
    return RunController(run_id)


app = create_app()


_LANDING_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>FastTexture</title>
<style>body{font-family:ui-sans-serif,system-ui;background:#141416;color:#e8e8ea;
padding:40px;max-width:720px;margin:auto}code{color:#8fd3ff}a{color:#8fd3ff}</style>
</head><body>
<h1>FastTexture API</h1>
<p>Backend is running. The web UI bundle was not found — build <code>ui/</code>
(<code>npm run build</code>) or use the CLI:</p>
<ul>
 <li><code>fasttexture demo</code> — complete offline sample run</li>
 <li><code>fasttexture status</code> — list runs</li>
 <li><code>fasttexture ui</code> — start this server</li>
</ul>
<p>API docs: <code>/api/docs</code> · health: <code>/api/health</code></p>
</body></html>
"""
