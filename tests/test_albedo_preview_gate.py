"""Albedo Preview gate: BaseColor-only 3D preview before any PBR map generation."""
from __future__ import annotations

from pathlib import Path

from conftest import small_settings

from fasttexture.core.schemas import PBRProviderName, RunState
from fasttexture.pipeline import pbr_stage
from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.providers.pbr.derived import DerivedPBRProvider


class CountingFal:
    name = "fal"
    paid = True

    def __init__(self) -> None:
        self.calls: list[str] = []

    def available(self) -> bool:
        return True

    def generate(self, req):
        from fasttexture.providers.base import PBRResult

        self.calls.append(req.view)
        base = DerivedPBRProvider().generate(req)
        return PBRResult(
            channels=dict(base.channels),
            provenance={**base.provenance, "provider": "fal",
                        "channels": {k: {"source": "pbr_cloud", "provider": "fal"}
                                     for k in base.channels}},
            paid=True, cost_usd=0.0,
        )


def _to_albedo_review(workspace: Path, monkeypatch, *, fake: CountingFal):
    from fasttexture.providers import registry

    real_get = registry.get_pbr_provider
    monkeypatch.setattr(pbr_stage, "get_pbr_provider",
                        lambda name: fake if str(name) == "fal" else real_get(name))
    run_id = create_run(workspace, name="albedo_gate", demo=True, sample="synthetic",
                        provider="demo", auto_approve=True, settings=small_settings())
    ctrl = RunController(run_id)
    for _ in range(30):
        doc = ctrl.load()
        if doc.state == RunState.ALBEDO_REVIEW:
            break
        ctrl.action("next")
    doc = ctrl.load()
    assert doc.state == RunState.ALBEDO_REVIEW, doc.errors
    return run_id, ctrl


def test_albedo_preview_is_baked_before_any_pbr_maps(workspace: Path, monkeypatch):
    fake = CountingFal()
    run_id, ctrl = _to_albedo_review(workspace, monkeypatch, fake=fake)
    doc = ctrl.load()

    # albedo-only preview exists on the 3D model
    assert doc.albedo_preview is not None
    assert doc.albedo_preview["glb"] == "preview/albedo.glb"
    assert (ctrl.dir / "preview" / "albedo.glb").is_file()
    assert (ctrl.dir / "preview" / "albedo" / "BaseColor.png").is_file()
    assert doc.latest_preview_glb == "preview/albedo.glb"
    # only BaseColor was baked; no final bake, no PBR map calls yet
    assert doc.latest_bake is None and doc.bakes == []
    assert not (ctrl.dir / "bake").exists() or not any((ctrl.dir / "bake").iterdir())
    assert all(v.pbr is None for v in doc.views)
    assert fake.calls == [], "PBR maps must not be generated before albedo approval"
    assert "albedo preview" in doc.next_action.lower()
    assert "pbr" in doc.next_action.lower()

    # switch the run to fal and approve: NOW PBR maps are generated
    ctrl.update_settings({"pbr_provider": PBRProviderName.FAL.value})
    res = ctrl.action("next")
    doc = ctrl.load()
    assert doc.state == RunState.PBR_REVIEW, res
    accepted = [v.name for v in doc.views if v.status.value == "accepted"]
    assert sorted(fake.calls) == sorted(accepted)
    assert all(v.pbr is not None for v in doc.views if v.status.value == "accepted")


def test_editing_views_in_albedo_review_invalidates_preview_and_rebuilds_free(
    workspace: Path, monkeypatch
):
    fake = CountingFal()
    _, ctrl = _to_albedo_review(workspace, monkeypatch, fake=fake)
    doc = ctrl.load()
    target = next(v.name for v in doc.views if v.status.value == "accepted")
    ctrl.action("retry", view=target)   # regenerate one view from albedo review
    doc = ctrl.load()
    assert doc.state == RunState.VIEWS
    assert doc.albedo_preview is None
    assert doc.latest_preview_glb is None
    assert fake.calls == []

    # Next rebuilds the free albedo preview with the updated views, still no PBR
    ctrl.action("next")
    doc = ctrl.load()
    assert doc.state == RunState.ALBEDO_REVIEW
    assert doc.albedo_preview is not None
    assert fake.calls == []
