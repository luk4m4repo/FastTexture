"""Manual web mode: jobs are produced, zero paid API calls are ever made."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import small_settings

from fasttexture.core.errors import FastTextureError
from fasttexture.core.schemas import RunState
from fasttexture.pipeline.controller import RunController, create_run


class PaidCallGuard:
    """Provider factory that fails the test if a paid provider is used."""

    def __init__(self) -> None:
        self.requested: list[str] = []

    def __call__(self, name):
        from fasttexture.providers.registry import get_image_provider

        self.requested.append(str(name))
        assert str(name) in {"web_manual", "demo"}, \
            f"paid provider {name} requested in web_manual mode!"
        return get_image_provider(name)


def _job_dirs(ctrl: RunController) -> list[Path]:
    jobs = ctrl.dir / "web_jobs"
    return sorted(d for d in jobs.iterdir() if d.is_dir()) if jobs.exists() else []


def _import_ready_jobs(ctrl: RunController) -> int:
    """Operator simulation: drop the matching clay render as result.png."""
    imported = 0
    for j in _job_dirs(ctrl):
        meta_path = j / "job.json"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("status") != "pending":
            continue
        view = meta.get("view", "")
        if not view:
            continue
        if (j / "result.png").exists():
            ctrl.action("import_web")
            imported += 1
            continue
        clay = ctrl.dir / "view_packets" / view / "clay.png"
        if clay.exists():
            shutil.copy2(clay, j / "result.png")
            ctrl.action("import_web")
            imported += 1
    return imported


def test_web_manual_full_flow_zero_paid_calls(workspace: Path, sample_assets,
                                              monkeypatch: pytest.MonkeyPatch):
    mesh_rel, refs = sample_assets
    run_id = create_run(workspace, name="web_run", mesh_path=mesh_rel,
                        reference_paths=refs, provider="web_manual",
                        auto_approve=False, views=6, settings=small_settings())
    guard = PaidCallGuard()
    monkeypatch.setattr("fasttexture.pipeline.controller.get_image_provider", guard)
    ctrl = RunController(run_id)

    # advance to the style stage
    for _ in range(3):
        ctrl.action("next")
        if ctrl.load().state == RunState.STYLE_DRAFT:
            break
    assert ctrl.load().state == RunState.STYLE_DRAFT

    # next creates the manual style-sheet job (no API call)
    res = ctrl.action("next")
    assert "manual web job" in res["message"] or "web" in res["message"].lower()
    jobs = _job_dirs(ctrl)
    assert jobs, "job folder was not created"
    job = jobs[0]
    assert (job / "prompt.txt").exists()
    assert (job / "README.md").exists()
    assert (job / "save_here.txt").exists()
    assert list((job / "references").glob("*")), "references were not copied"
    assert "no paid api calls" in (job / "README.md").read_text(encoding="utf-8").lower()

    # waiting must NOT create a second job folder (idempotent)
    ctrl.action("next")
    assert len(_job_dirs(ctrl)) == 1, "duplicate job folder created"

    # operator saves the turnaround as the style sheet result and imports it
    shutil.copy2(ctrl.dir / "view_packets" / "clay_turnaround.png",
                 job / "result.png")
    ctrl.action("import_web")
    doc = ctrl.load()
    assert doc.style_sheet and (ctrl.dir / doc.style_sheet).exists()

    # run the whole pipeline: next + operator imports, until the run is done
    for _ in range(140):
        doc = ctrl.load()
        if doc.state == RunState.DONE:
            break
        if doc.state == RunState.NEEDS_STYLE_REVIEW:
            ctrl.action("approve_style")     # operator verdict
            continue
        try:
            ctrl.action("next")
        except FastTextureError:
            pass
        _import_ready_jobs(ctrl)
    doc = ctrl.load()
    assert doc.state == RunState.DONE, f"web run stuck at {doc.state.value}"

    # THE gate: no paid provider was ever requested, nothing was spent
    assert guard.requested, "web_manual provider should have been requested"
    assert all(n in {"web_manual", "demo"} for n in guard.requested)
    assert doc.budget.paid_calls == 0
    assert doc.budget.cost_usd == 0.0

    # every image came from the operator, not an API
    generated = [v for v in doc.views if v.generated]
    assert len(generated) == len(doc.views)
    assert all(v.provider == "web_manual" for v in generated)
    # and the run still produced a full bake + share
    assert doc.latest_bake is not None
    assert doc.share and (ctrl.dir / doc.share["path"] / "index.html").exists()
