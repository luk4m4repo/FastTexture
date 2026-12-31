"""Idempotency: repeated execution never duplicates a provider call."""
from __future__ import annotations

from pathlib import Path

from conftest import CountingProvider, small_settings

from fasttexture.core.schemas import RunState
from fasttexture.pipeline.controller import RunController, create_run


def _advance(ctrl: RunController, until: RunState, limit: int = 80) -> None:
    for _ in range(limit):
        doc = ctrl.load()
        if doc.state == until:
            return
        assert doc.state not in {RunState.DONE, RunState.FAILED}, \
            f"run ended early at {doc.state}"
        ctrl.action("next")
    raise AssertionError(f"did not reach {until}")


def test_full_run_calls_each_job_once(workspace: Path, counting_demo: CountingProvider):
    run_id = create_run(workspace, name="idem", demo=True, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id, image_provider=counting_demo)
    _advance(ctrl, RunState.DONE)
    first_pass = list(counting_demo.calls)
    assert len(first_pass) > 0
    # every (kind, view) pair is unique — no job ever ran twice
    assert len(first_pass) == len(set(first_pass))

    # simulate a crash right after the style sheet job was cached but before
    # the pointer/version was written: re-entering the stage must reuse the cache
    store = ctrl.store
    doc = store.load()
    cached_calls = len(counting_demo.calls)
    doc.style_sheet = None
    doc.state = RunState.STYLE_DRAFT
    doc.style_approved = False
    node = doc.node("style_draft")
    if node:
        node.params["sheet_version"] = 0     # crash happened before the bump
    store.save(doc, emit=False)

    res = ctrl.action("next")
    assert "cached" in res["message"] or ctrl.load().style_sheet, res
    assert len(counting_demo.calls) == cached_calls, "style sheet was regenerated!"


def test_crash_before_view_record_resumes_from_cache(workspace: Path,
                                                      counting_demo: CountingProvider):
    """Job finished, view record lost → the cached image is reused, not re-bought."""
    run_id = create_run(workspace, name="idem2", demo=True, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id, image_provider=counting_demo)
    _advance(ctrl, RunState.VIEWS)

    doc = ctrl.load()
    clay = ctrl.dir / "view_packets" / "front" / "clay.png"
    kwargs = dict(kind="view", view_name="front",
                  prompt="same prompt, same refs, same seed",
                  refs=[clay],
                  meta={"kind": "view", "view": "front", "run_root": str(ctrl.dir),
                        "run_id": run_id, "clay": str(clay)})
    out1 = ctrl._generate_image(doc, **kwargs)
    assert out1["status"] == "done"
    calls = len(counting_demo.calls)

    # simulate the crash: run.json never recorded the view, but the job cache
    # and the image on disk exist
    out2 = ctrl._generate_image(ctrl.load(), **kwargs)
    assert out2["status"] == "done"
    assert out2["path"] == out1["path"]
    assert out2["key"] == out1["key"]
    assert len(counting_demo.calls) == calls, \
        "cached image was regenerated — paid call duplicated"
    assert (ctrl.dir / out1["path"]).exists()


def test_rebake_after_done_makes_no_calls(workspace: Path, counting_demo: CountingProvider):

    run_id = create_run(workspace, name="idem3", demo=True, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id, image_provider=counting_demo)
    _advance(ctrl, RunState.DONE)
    calls = len(counting_demo.calls)

    ctrl.action("bake")          # free re-bake from saved artifacts
    doc = ctrl.load()
    assert doc.latest_bake == 2
    assert len(counting_demo.calls) == calls, "re-bake must not call any provider"
    # recipe exists for both versions
    assert (ctrl.dir / "bake" / "v1" / "bake_recipe.json").exists()
    assert (ctrl.dir / "bake" / "v2" / "bake_recipe.json").exists()
