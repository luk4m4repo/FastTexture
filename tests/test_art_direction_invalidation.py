"""Art-direction / provider changes must regenerate the style look sheet first."""
from __future__ import annotations

from pathlib import Path

from conftest import small_settings

from fasttexture.core.schemas import RunState
from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.providers.image.demo import DemoImageProvider


class PromptRecorder:
    """Wraps a provider and records (kind, view, prompt)."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.records: list[tuple[str, str, str]] = []

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def paid(self) -> bool:
        return getattr(self.inner, "paid", False)

    def available(self) -> bool:
        return self.inner.available()

    def generate(self, req):
        self.records.append((req.kind, req.view, req.prompt))
        return self.inner.generate(req)


def _new_run(workspace: Path):
    run_id = create_run(
        workspace, name="art_change", demo=True, sample="synthetic",
        provider="demo", auto_approve=True, settings=small_settings(),
    )
    rec = PromptRecorder(DemoImageProvider())
    ctrl = RunController(run_id, image_provider=rec)
    # advance to "style sheet generated" (state style_draft + style_sheet set)
    for _ in range(8):
        doc = ctrl.load()
        if doc.state == RunState.STYLE_DRAFT and doc.style_sheet:
            break
        ctrl.action("next")
    doc = ctrl.load()
    assert doc.state == RunState.STYLE_DRAFT and doc.style_sheet, doc.errors
    return ctrl, rec


def test_art_direction_change_resets_to_style_sheet_step(workspace: Path):
    ctrl, rec = _new_run(workspace)
    doc = ctrl.load()
    first_sheet = doc.style_sheet
    # 6 views → primary 2x2 anchor sheet (front/right/back/left) + top/bottom sheet
    assert len([r for r in rec.records if r[0] == "style_sheet"]) == 2
    assert len(doc.design_sheets) == 2
    assert not [r for r in rec.records if r[0] == "view"]
    assert "views" in doc.next_action.lower()  # before edit: look sheet is ready

    res = ctrl.put_art_direction("# New direction\nmatte blue panels, clean edges")
    doc = ctrl.load()
    assert doc.state == RunState.STYLE_DRAFT
    assert doc.style_sheet is None
    assert doc.style_approved is False
    assert "style_draft" in res["stale_nodes"]
    assert doc.next_action.lower().find("look sheet") >= 0
    assert "views" not in doc.next_action.lower()
    # no paid view call happened just from saving the prompt
    assert not [r for r in rec.records if r[0] == "view"]

    # Next must regenerate the style sheet (new prompt), not the 10 views
    msg = ctrl.action("next")["message"]
    doc = ctrl.load()
    assert "style sheet ready" in msg.lower()
    assert doc.state == RunState.STYLE_DRAFT
    assert doc.style_sheet and doc.style_sheet != first_sheet
    style_calls = [r for r in rec.records if r[0] == "style_sheet"]
    assert len(style_calls) == 4
    assert "matte blue panels" in style_calls[-1][2]
    prompt_file = (ctrl.dir / doc.style_sheet).parent / "prompt.txt"
    assert "matte blue panels" in prompt_file.read_text(encoding="utf-8")
    # now that the new look sheet exists, Next says views (expected)
    assert "views" in doc.next_action.lower()

    # saving identical text again must not invalidate anything
    before = ctrl.load().style_sheet
    res2 = ctrl.put_art_direction((ctrl.dir / doc.art_direction_path).read_text(encoding="utf-8"))
    assert res2["stale_nodes"] == []
    assert ctrl.load().style_sheet == before


def test_art_direction_change_after_views_resets_views_and_regenerates(workspace: Path):
    ctrl, rec = _new_run(workspace)
    # generate all views with the original art direction
    for _ in range(10):
        if ctrl.load().state in {RunState.PBR, RunState.PBR_REVIEW, RunState.DONE}:
            break
        ctrl.action("next")
    doc = ctrl.load()
    assert doc.state in {RunState.PBR, RunState.PBR_REVIEW}, doc.errors
    assert any(v.generated for v in doc.views)
    assert len([r for r in rec.records if r[0] == "view"]) == len(doc.views)

    ctrl.put_art_direction("rusty orange hull with white stencils")
    doc = ctrl.load()
    assert doc.state == RunState.STYLE_DRAFT
    assert doc.style_sheet is None
    assert all(v.status.value == "pending" and not v.generated and not v.pbr for v in doc.views)
    assert "look sheet" in doc.next_action.lower()

    # old style sheet must not be reused; new views must carry the new prompt
    ctrl.action("next")  # regenerate style sheet
    doc = ctrl.load()
    assert doc.style_sheet
    style_prompt = (ctrl.dir / doc.style_sheet).parent / "prompt.txt"
    assert "rusty orange hull" in style_prompt.read_text(encoding="utf-8")
    for _ in range(10):
        if any(r[0] == "view" and "rusty orange hull" in r[2] for r in rec.records):
            break
        ctrl.action("next")
    new_view_calls = [r for r in rec.records if r[0] == "view" and "rusty orange hull" in r[2]]
    assert new_view_calls, "views were not regenerated with the new art direction"


def test_legacy_stale_style_sheet_self_heals_on_next(workspace: Path):
    """Old runs marked stale with style_draft still set: Next regenerates style sheet."""
    ctrl, rec = _new_run(workspace)
    doc = ctrl.load()
    # simulate the old behaviour: style stale, style_sheet/state left untouched
    ctrl.store.mark_stale(doc, ["style_draft"])
    ctrl.store.save(doc)
    assert "style_draft" in ctrl.load().stale_nodes
    hinted = ctrl.store.load()
    assert "look sheet" in hinted.next_action.lower()
    assert "stale" in hinted.next_action.lower()
    assert "views" not in hinted.next_action.lower()

    msg = ctrl.action("next")["message"]
    doc = ctrl.load()
    assert "style sheet ready" in msg.lower()
    assert doc.stale_nodes == []
    assert len([r for r in rec.records if r[0] == "style_sheet"]) == 4
    assert not [r for r in rec.records if r[0] == "view"]


def test_provider_change_with_outputs_resets_to_style_sheet(workspace: Path):
    ctrl, rec = _new_run(workspace)
    res = ctrl.update_settings({"provider": "openai"})
    doc = ctrl.load()
    assert "provider" in res["changed"]
    assert doc.state == RunState.STYLE_DRAFT
    assert doc.style_sheet is None
    assert "style_draft" in res["stale_nodes"]
    assert "look sheet" in doc.next_action.lower()
