"""Retry actions: single view retry regenerates now; retry_all_views batches."""
from __future__ import annotations

from pathlib import Path

from conftest import small_settings

from fasttexture.core.schemas import RunState
from fasttexture.pipeline.controller import RunController, create_run


def _advance_to_views(ctrl: RunController) -> None:
    for _ in range(30):
        doc = ctrl.load()
        if doc.state == RunState.VIEWS and all(v.generated for v in doc.views):
            return
        ctrl.action("next")
    raise AssertionError("run never generated its views")


def test_single_view_retry_regenerates_immediately(workspace: Path):
    run_id = create_run(workspace, name="retry_one", demo=True, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    _advance_to_views(ctrl)
    doc = ctrl.load()
    view = doc.view("front")
    old_version = view.version
    res = ctrl.action("retry", view="front")
    assert "front" in res["message"]
    doc2 = ctrl.load()
    v2 = doc2.view("front")
    assert v2.status.value in {"accepted", "needs_review"}
    assert v2.generated
    assert v2.version > old_version
    assert v2.registration is not None
    assert (ctrl.dir / v2.generated).exists()


def test_retry_all_views_regenerates_whole_set(workspace: Path):
    run_id = create_run(workspace, name="retry_all", demo=True, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    _advance_to_views(ctrl)
    before = {v.name: v.version for v in ctrl.load().views}
    res = ctrl.action("retry_all_views")
    assert "retry all" in res["message"].lower()
    doc = ctrl.load()
    assert doc.state in {RunState.VIEWS, RunState.PBR}
    for v in doc.views:
        assert v.generated and (ctrl.dir / v.generated).exists()
        assert v.version > before[v.name], f"{v.name} was not regenerated"
