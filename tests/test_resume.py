"""Crash during PBR resumes at the exact unfinished view."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import small_settings

from fasttexture.core.schemas import PBRProviderName, RunState
from fasttexture.pipeline import pbr_stage
from fasttexture.pipeline.controller import RunController, create_run


class CountingFal:
    """Working fal stand-in that records which views it processed."""

    name = "fal"
    paid = True

    def __init__(self, fail_on: set[str] | None = None, crash_on: set[str] | None = None):
        self._derived = _derived()
        self.fail_on = fail_on or set()
        self.crash_on = crash_on or set()
        self.calls: list[str] = []

    def available(self) -> bool:
        return True

    def generate(self, req):
        from fasttexture.providers.base import PBRResult

        self.calls.append(req.view)
        if req.view in self.crash_on:
            raise RuntimeError(f"simulated crash during PBR of {req.view}")
        if req.view in self.fail_on:
            raise RuntimeError(f"simulated hard failure of {req.view}")
        base = self._derived.generate(req)
        return PBRResult(
            channels=dict(base.channels),
            provenance={**base.provenance, "provider": "fal",
                        "channels": {k: {"source": "pbr_cloud", "provider": "fal"}
                                     for k in base.channels}},
            paid=True, cost_usd=0.0,
        )


def _derived():
    from fasttexture.providers.pbr.derived import DerivedPBRProvider

    return DerivedPBRProvider()


def _run_to_pbr_state(workspace: Path, sample_assets) -> RunController:
    mesh_rel, refs = sample_assets
    run_id = create_run(workspace, name="resume_run", mesh_path=mesh_rel,
                        reference_paths=refs, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    for _ in range(60):
        doc = ctrl.load()
        if doc.state == RunState.ALBEDO_REVIEW:
            return ctrl
        ctrl.action("next")
    raise AssertionError("run never reached the Albedo Preview state")


def test_crash_mid_pbr_resumes_at_unfinished_view(workspace: Path, sample_assets,
                                                  monkeypatch: pytest.MonkeyPatch):
    ctrl = _run_to_pbr_state(workspace, sample_assets)
    doc = ctrl.load()
    accepted = [v.name for v in doc.views if v.status.value == "accepted"]
    assert len(accepted) >= 2
    doc.settings.pbr_provider = PBRProviderName.FAL
    ctrl.store.save(doc, emit=False)

    view1, view2 = accepted[0], accepted[1]
    crashing = CountingFal(crash_on={view2})
    monkeypatch.setattr(pbr_stage, "get_pbr_provider",
                        lambda name: crashing if name == "fal" else _derived())

    # one Next batches through the accepted views: view 1 completes, then
    # view 2 crashes the process; finished work must already be persisted
    with pytest.raises(RuntimeError):
        ctrl.action("next")

    doc = ctrl.load()
    assert doc.view(view1).pbr is not None, "view1 progress must survive the crash"
    assert doc.view(view2).pbr is None
    assert doc.state == RunState.PBR, "state must stay resumable"

    # --- "restart": fresh controller, provider now healthy ---------------- #
    resumed = RunController(ctrl.run_id)
    healthy = CountingFal()
    monkeypatch.setattr(pbr_stage, "get_pbr_provider",
                        lambda name: healthy if name == "fal" else _derived())

    for _ in range(40):
        doc = resumed.load()
        if doc.state == RunState.DONE:
            break
        resumed.action("next")

    doc = resumed.load()
    assert doc.state == RunState.DONE
    # the resumed run only processed the unfinished views — never view1 again
    assert view1 not in healthy.calls, "finished view was re-processed after resume"
    assert view2 in healthy.calls, "unfinished view was not resumed"
    assert all(doc.view(v).pbr is not None for v in accepted)
    assert doc.view(view1).pbr.provider == "fal"


def test_crash_during_view_generation_resumes(workspace: Path, sample_assets,
                                              monkeypatch: pytest.MonkeyPatch):
    """Crash on the 3rd view: the first two images are never re-requested."""
    from conftest import CountingProvider

    from fasttexture.providers.image.demo import DemoImageProvider

    mesh_rel, refs = sample_assets
    run_id = create_run(workspace, name="crash_views", mesh_path=mesh_rel,
                        reference_paths=refs, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())

    class CrashingDemo(CountingProvider):
        def generate(self, req):
            if req.kind == "view" and len([c for c in self.calls if ":view:" in c]) >= 3:
                raise RuntimeError("simulated crash during view generation")
            return super().generate(req)

    crashing = CrashingDemo(DemoImageProvider())
    ctrl = RunController(run_id, image_provider=crashing)
    with pytest.raises(RuntimeError):
        for _ in range(60):
            if ctrl.load().state == RunState.VIEWS and \
                    sum(1 for c in crashing.calls if ":view:" in c) >= 3:
                ctrl.action("next")
                break
            ctrl.action("next")

    # fresh controller with a healthy provider resumes where it stopped
    healthy = CountingProvider(DemoImageProvider())
    resumed = RunController(run_id, image_provider=healthy)
    for _ in range(80):
        if resumed.load().state == RunState.DONE:
            break
        resumed.action("next")
    doc = resumed.load()
    assert doc.state == RunState.DONE
    # views the crashing provider had produced are never generated again
    done_before = {c.split(":", 2)[2] for c in crashing.calls if ":view:" in c}
    done_after = {c.split(":", 2)[2] for c in healthy.calls if ":view:" in c}
    assert done_before.isdisjoint(done_after), \
        f"regenerated after crash: {done_before & done_after}"
    generated = [v for v in doc.views if v.generated]
    assert len(generated) == len(doc.views)
