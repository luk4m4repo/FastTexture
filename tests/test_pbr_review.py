"""PBR acceptance gate: cloud PBR maps require review before baking."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import small_settings

from fasttexture.core.schemas import PBRProviderName, RunState
from fasttexture.pipeline import pbr_stage
from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.providers.pbr.derived import DerivedPBRProvider


class FakeFal:
    name = "fal"
    paid = True

    def available(self) -> bool:
        return True

    def generate(self, req):
        derived = DerivedPBRProvider().generate(req)
        derived.provenance = {
            **derived.provenance,
            "provider": "fal",
            "channels": {k: {"source": "pbr_cloud", "provider": "fal"}
                         for k in derived.channels},
        }
        derived.paid = True
        derived.cost_usd = 0.0
        return derived


def test_cloud_pbr_requires_acceptance_before_bake(workspace: Path,
                                                   monkeypatch: pytest.MonkeyPatch):
    from fasttexture.providers import registry

    real_get = registry.get_pbr_provider
    monkeypatch.setattr(pbr_stage, "get_pbr_provider",
                        lambda name: FakeFal() if str(name) == "fal" else real_get(name))
    run_id = create_run(workspace, name="pbr_review", demo=True, provider="demo",
                        auto_approve=False, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    for _ in range(30):
        doc = ctrl.load()
        if doc.state == RunState.ALBEDO_REVIEW:
            break
        ctrl.action("next")
    doc = ctrl.load()
    assert doc.state == RunState.ALBEDO_REVIEW
    doc.settings.pbr_provider = PBRProviderName.FAL
    ctrl.store.save(doc, emit=False)

    res = ctrl.action("next")   # approve albedo preview -> compute PBR maps
    doc = ctrl.load()
    assert doc.state == RunState.PBR_REVIEW, res
    acc = [v for v in doc.views if v.status.value == "accepted"]
    assert acc and all(v.pbr and v.pbr.accepted is False for v in acc)

    res = ctrl.action("next")
    assert ctrl.load().state == RunState.PBR_REVIEW
    assert "awaiting review" in res["message"]

    ctrl.action("accept_all_pbr")
    res = ctrl.action("next")
    assert ctrl.load().state == RunState.BAKE, res
    doc = ctrl.load()
    assert all(v.pbr.accepted for v in doc.views if v.pbr)


def test_reject_pbr_falls_back_to_derived(workspace: Path,
                                          monkeypatch: pytest.MonkeyPatch):
    from fasttexture.providers import registry

    real_get = registry.get_pbr_provider
    monkeypatch.setattr(pbr_stage, "get_pbr_provider",
                        lambda name: FakeFal() if str(name) == "fal" else real_get(name))
    run_id = create_run(workspace, name="pbr_reject", demo=True, provider="demo",
                        auto_approve=False, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    for _ in range(30):
        doc = ctrl.load()
        if doc.state == RunState.ALBEDO_REVIEW:
            break
        ctrl.action("next")
    doc = ctrl.load()
    doc.settings.pbr_provider = PBRProviderName.FAL
    ctrl.store.save(doc, emit=False)
    ctrl.action("next")  # approve albedo preview -> compute cloud PBR -> PBR_REVIEW
    doc = ctrl.load()
    target = next(v for v in doc.views if v.status.value == "accepted")
    ctrl.action("reject_pbr", view=target.name)
    doc = ctrl.load()
    v = doc.view(target.name)
    assert v.pbr.accepted is True
    assert v.pbr.provider == "derived"
    assert "rejected" in (v.pbr.review_note or "")
