"""Manual web provider: creates Gemini-web job folders, makes **zero paid
API calls**, and imports operator-saved results from the job folder/inbox.

Job folder layout (contract):

    web_jobs/<job_id>/
        prompt.txt      the exact prompt to paste into the web UI
        references/     ordered reference images
        README.md       step-by-step instructions (explicitly non-paid)
        save_here.txt   where to save the result (result.png)
        job.json        machine-readable job record
        result.png      dropped here by the operator (or the inbox)
"""
from __future__ import annotations

import datetime as _dt
import json
import shutil
from pathlib import Path
from typing import Any

from ...core.errors import ProviderError
from ...core.workspace import atomic_write_text, rel_to, sanitize_filename
from ..base import ImageProvider, ImageRequest, ImageResult, now_iso, refs_digest

README_TEMPLATE = """# Manual web job {job_id}

This job makes **no paid API calls**. You generate the image by hand in the
Gemini web UI and import it back.

1. Open `prompt.txt` and copy everything.
2. Open the Gemini web app (gemini.google.com) in your browser.
3. Paste the prompt, then upload every image in `references/` **in order**.
4. Generate the image. If the silhouette/camera drifts, regenerate — the
   importer checks geometry before accepting.
5. Save the result into this folder as `result.png`
   (you can also drop it into `<workspace>/inbox/<run_id>/`).
6. Import it: `fasttexture import-web {run_id}` (or the *import_web* action
   in the UI).

Nothing in this folder ever leaves your machine until you run an explicit
import; FastTexture never logs into the web UI for you.
"""

SAVE_HERE = """Save the generated image HERE, in this folder, as: result.png

Allowed formats: png / jpg / jpeg / webp.
Do not rename it to anything else; the importer looks for result.* here or
in the run's inbox folder.
"""


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def job_id_for(key: str) -> str:
    return "j_" + key[:12]


class WebManualImageProvider(ImageProvider):
    """Never performs network I/O.  ``generate`` creates/refreshes a job."""

    name = "web_manual"
    paid = False

    def available(self) -> bool:
        return True

    def generate(self, req: ImageRequest) -> ImageResult:
        run_root = Path(req.meta.get("run_root", ""))
        if not str(run_root):
            raise ProviderError("web_manual: missing run_root meta", provider=self.name)
        key = req.meta.get("key") or refs_digest(list(req.refs))
        job_id = job_id_for(str(key))
        job_dir = run_root / "web_jobs" / job_id

        # Already imported? Return the operator's image (still free).
        existing = collect_result(job_dir)
        if existing is not None:
            return ImageResult(
                data=existing.read_bytes(),
                mime=_mime(existing),
                provenance=self._prov(req, job_id, imported=True),
                paid=False, cost_usd=0.0,
            )

        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "references").mkdir(exist_ok=True)
        atomic_write_text(job_dir / "prompt.txt", req.prompt)
        atomic_write_text(job_dir / "README.md", README_TEMPLATE.format(job_id=job_id, run_id=req.meta.get("run_id", "")))
        atomic_write_text(job_dir / "save_here.txt", SAVE_HERE)
        for i, ref in enumerate(req.refs):
            ref = Path(ref)
            if ref.exists():
                shutil.copy2(ref, job_dir / "references" / f"{i:02d}_{sanitize_filename(ref.name)}")
        atomic_write_text(job_dir / "job.json", json.dumps({
            "job_id": job_id,
            "kind": req.kind,
            "view": req.view,
            "key": str(key),
            "seed": req.seed,
            "version": int(req.meta.get("version", 0)),
            "created_at": now_iso(),
            "status": "pending",
        }, indent=2))

        return ImageResult(
            data=b"", mime="image/png",
            provenance=self._prov(req, job_id, imported=False),
            paid=False, cost_usd=0.0, pending=True,
            job_dir=rel_to(run_root, job_dir),
        )

    @staticmethod
    def _prov(req: ImageRequest, job_id: str, *, imported: bool) -> dict[str, Any]:
        return {
            "provider": "web_manual", "model": "gemini-web (operator)",
            "seed": req.seed, "kind": req.kind, "view": req.view,
            "ai": True, "paid": False, "cost_usd": 0.0,
            "job_id": job_id, "imported": imported,
            "refs_sha": refs_digest(list(req.refs)), "at": now_iso(),
        }


def collect_result(job_dir: Path) -> Path | None:
    """Find an operator-provided result image inside a job folder."""
    for name in sorted(job_dir.glob("result.*")):
        if name.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            return name
    return None


def collect_inbox(job_dir: Path, inbox_dir: Path) -> Path | None:
    """Find a result for this job in the run's inbox folder."""
    if not inbox_dir.exists():
        return None
    job_id = job_dir.name
    candidates = [
        inbox_dir / f"{job_id}.png",
        inbox_dir / f"{job_id}.jpg",
        inbox_dir / f"{job_id}.jpeg",
        inbox_dir / f"{job_id}.webp",
        inbox_dir / job_id / "result.png",
        inbox_dir / job_id / "result.jpg",
    ]
    for c in candidates:
        if c.exists():
            return c
    # loose match: any image whose name starts with the job id
    for c in sorted(inbox_dir.iterdir()):
        if c.is_file() and c.stem.startswith(job_id) and c.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            return c
    return None


def list_jobs(run_root: Path) -> list[dict[str, Any]]:
    """Job folder summaries for the API/CLI."""
    out: list[dict[str, Any]] = []
    jobs_dir = Path(run_root) / "web_jobs"
    if not jobs_dir.exists():
        return out
    for d in sorted(jobs_dir.iterdir()):
        if not d.is_dir():
            continue
        record: dict[str, Any] = {"job_id": d.name, "path": f"web_jobs/{d.name}"}
        meta_path = d / "job.json"
        if meta_path.exists():
            try:
                record.update(json.loads(meta_path.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                pass
        record["has_result"] = collect_result(d) is not None
        prompt = d / "prompt.txt"
        record["prompt_preview"] = prompt.read_text(encoding="utf-8")[:400] if prompt.exists() else ""
        record["references"] = sorted(
            f"web_jobs/{d.name}/references/{p.name}" for p in (d / "references").glob("*")
        ) if (d / "references").exists() else []
        out.append(record)
    return out


def _mime(path: Path) -> str:
    return {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    }.get(path.suffix.lower(), "image/png")
