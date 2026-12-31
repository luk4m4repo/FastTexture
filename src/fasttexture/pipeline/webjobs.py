"""Manual-web job import: pick up operator-saved images (job folder or
inbox), register them as provider output with provenance. Zero paid calls."""
from __future__ import annotations

import datetime as _dt
import json
import shutil
from pathlib import Path
from typing import Any

from ..core.schemas import RunDoc, ViewStatus
from ..core.workspace import atomic_write_json
from ..providers.image.web_manual import collect_inbox, collect_result, list_jobs


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def inbox_dir(run_root: Path, run_id: str) -> Path:
    p = _workspace_of(run_root) / "inbox" / run_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def _workspace_of(run_root: Path) -> Path:
    # run_root = <workspace>/runs/<run_id>
    return run_root.parent.parent


def import_web_results(store, doc: RunDoc) -> dict[str, Any]:
    """Import every completed manual-web job; returns a summary."""
    run_root = store.dir
    inbox = inbox_dir(run_root, doc.run_id)
    imported: list[str] = []
    skipped: list[str] = []

    jobs_dir = run_root / "web_jobs"
    if not jobs_dir.exists():
        return {"imported": [], "skipped": [], "message": "no web jobs"}

    for job_folder in sorted(jobs_dir.iterdir()):
        if not job_folder.is_dir():
            continue
        meta_path = job_folder / "job.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if meta.get("status") not in (None, "pending"):
            continue
        view_name = meta.get("view", "")
        kind = meta.get("kind", "view")
        view = doc.view(view_name) if kind == "view" else None
        if kind == "view" and view is None:
            skipped.append(job_folder.name)
            continue
        if kind == "view" and view.generated and view.status in {
            ViewStatus.GENERATED, ViewStatus.ACCEPTED, ViewStatus.NEEDS_REVIEW}:
            meta["status"] = "already_done"
            atomic_write_json(meta_path, meta)
            continue

        image = collect_result(job_folder) or collect_inbox(job_folder, inbox)
        if image is None:
            skipped.append(job_folder.name)
            continue

        version = int(meta.get("version", (view.version + 1) if view else 1))
        # same folder naming as the controller uses for provider output
        out_dir = run_root / "generated_views" / (view_name or "style") / f"v{version}"
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / "image.png" if image.suffix.lower() == ".png" else out_dir / f"image{image.suffix.lower()}"
        shutil.copy2(image, dest)
        rel = dest.relative_to(run_root).as_posix()
        prov = {
            "provider": "web_manual",
            "model": "gemini-web (operator)",
            "kind": kind,
            "view": view_name,
            "ai": True,
            "paid": False,
            "cost_usd": 0.0,
            "imported_from": f"web_jobs/{job_folder.name}/{image.name}",
            "at": _now(),
            "note": "operator-generated in the Gemini web UI; imported manually",
        }
        atomic_write_json(out_dir / "provenance.json", prov)

        if view is not None:
            view.generated = rel
            view.version = version
            view.status = ViewStatus.GENERATED
            view.provider = "web_manual"
            view.registration = None     # registration happens on next
            view.pbr = None
            view.error = None
            view.updated_at = _now()

        # close the idempotency job record so the flow doesn't re-create jobs
        key = meta.get("key")
        if key:
            job_rec_path = run_root / "jobs" / f"{key}.json"
            if job_rec_path.exists():
                try:
                    rec = json.loads(job_rec_path.read_text(encoding="utf-8"))
                    rec["status"] = "done"
                    rec["outputs"] = [rel]
                    rec["provenance"] = {**rec.get("provenance", {}), **prov}
                    rec["at"] = _now()
                    atomic_write_json(job_rec_path, rec)
                except json.JSONDecodeError:
                    pass
        meta["status"] = "imported"
        meta["imported_at"] = _now()
        atomic_write_json(meta_path, meta)
        imported.append(view_name or job_folder.name)

    return {
        "imported": imported,
        "skipped": skipped,
        "message": f"imported {len(imported)} image(s)" if imported
        else "no completed job images found (save as result.png in the job folder or inbox)",
    }


def jobs_status(store, doc: RunDoc) -> list[dict[str, Any]]:
    run_root = store.dir
    inbox = inbox_dir(run_root, doc.run_id)
    out = list_jobs(run_root)
    for rec in out:
        folder = run_root / rec["path"]
        rec["inbox_result"] = collect_inbox(folder, inbox) is not None
    return out
