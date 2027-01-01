"""Reference-sheet merging for providers with small reference-count limits."""
from __future__ import annotations

from pathlib import Path

from conftest import CountingProvider, small_settings
from PIL import Image

from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.pipeline.ref_fit import fit_refs_for_provider
from fasttexture.providers.image.demo import DemoImageProvider


def _ref(tmp_path: Path, name: str, color: tuple[int, int, int]) -> Path:
    p = tmp_path / name
    Image.new("RGB", (256, 256), color).save(p, format="PNG")
    return p


def test_fit_refs_noop_when_within_limit(tmp_path: Path):
    refs = [_ref(tmp_path, f"r{i}.png", (i * 40, 50, 60)) for i in range(2)]
    out, prompt = fit_refs_for_provider(kind="view", view="front", prompt="hello",
                                        refs=refs, max_refs=4, run_root=tmp_path)
    assert out == refs and prompt == "hello"
    out2, prompt2 = fit_refs_for_provider(kind="view", view="front", prompt="hello",
                                          refs=refs, max_refs=0, run_root=tmp_path)
    assert out2 == refs and prompt2 == "hello"


def test_fit_refs_single_limit_builds_labelled_geometry_look_sheet(tmp_path: Path):
    clay = _ref(tmp_path, "clay.png", (220, 20, 20))     # red geometry
    style = _ref(tmp_path, "style.png", (20, 20, 220))   # blue look
    overlap = _ref(tmp_path, "overlap.png", (20, 200, 20))
    out, prompt = fit_refs_for_provider(kind="view", view="front", prompt="BASE",
                                        refs=[clay, style, overlap], max_refs=1,
                                        run_root=tmp_path)
    assert len(out) == 1
    assert out[0].exists() and out[0].parent == tmp_path / "view_packets" / "front"
    assert "two-panel reference sheet" in prompt
    assert "LEFT panel is the exact clay render" in prompt
    assert prompt.startswith("BASE")
    with Image.open(out[0]) as img:
        assert img.size == (1024, 1024)
        # left half contains red-ish pixels (clay), right half contains blue/green (look refs)
        left = img.crop((0, 60, 500, 1024)).convert("RGB")
        right = img.crop((520, 60, 1024, 1024)).convert("RGB")
        lp = list(left.getdata())
        rp = list(right.getdata())
        assert any(r > 150 and g < 80 and b < 80 for r, g, b in lp)
        assert not any(r > 150 and g < 80 and b < 80 for r, g, b in rp)


def test_fit_refs_two_limit_keeps_clay_and_merges_look_refs(tmp_path: Path):
    refs = [_ref(tmp_path, f"r{i}.png", (50 * i, 80, 150)) for i in range(4)]
    out, prompt = fit_refs_for_provider(kind="view", view="back", prompt="BASE",
                                        refs=refs, max_refs=2, run_root=tmp_path)
    assert len(out) == 2
    assert out[0] == refs[0]                       # clay untouched
    assert out[1].exists() and "refs_merged_" in out[1].name
    assert "SECOND attached image is a combined look-reference sheet" in prompt
    # deterministic reuse when called again with same inputs
    out_b, _ = fit_refs_for_provider(kind="view", view="back", prompt="BASE",
                                     refs=refs, max_refs=2, run_root=tmp_path)
    assert out_b[1] == out[1]


def test_fit_refs_style_sheet_merges_overflow(tmp_path: Path):
    refs = [_ref(tmp_path, f"s{i}.png", (30 * i, 100, 200)) for i in range(3)]
    out, prompt = fit_refs_for_provider(kind="style_sheet", view="", prompt="SHEET",
                                        refs=refs, max_refs=1, run_root=tmp_path)
    assert len(out) == 1 and out[0].exists()
    assert "combined reference sheet" in prompt


class _Recorder(CountingProvider):
    def __init__(self, inner) -> None:
        super().__init__(inner)
        self.requests: list[tuple[str, list[str], str]] = []

    def generate(self, req):
        self.requests.append((req.kind, [str(p) for p in req.refs], req.prompt))
        return super().generate(req)


def test_controller_merges_refs_for_single_reference_provider(workspace: Path, monkeypatch):
    # custom provider defaults to max_refs=1 (one merged reference sheet)
    monkeypatch.setenv("FASTTEXTURE_CUSTOM_API_KEY", "test-key")
    monkeypatch.setenv("FASTTEXTURE_CUSTOM_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("FASTTEXTURE_CUSTOM_MODEL", "some/model")
    run_id = create_run(
        workspace, name="merge_refs", demo=True, sample="synthetic",
        provider="custom", auto_approve=True, settings=small_settings(),
    )
    recorder = _Recorder(DemoImageProvider())
    ctrl = RunController(run_id, image_provider=recorder)
    for _ in range(12):
        doc = ctrl.load()
        if doc.state.value in {"pbr", "pbr_review", "done", "failed"}:
            break
        ctrl.action("next")
    kinds = [k for k, _, _ in recorder.requests]
    assert "style_sheet" in kinds
    view_reqs = [(refs, prompt) for k, refs, prompt in recorder.requests if k == "view"]
    assert view_reqs, "expected at least one view request"
    for refs, prompt in view_reqs:
        assert len(refs) == 1
        assert refs[0].endswith(".png") and "refs_merged_" in refs[0]
        assert "two-panel reference sheet" in prompt
    style_reqs = [(refs, prompt) for k, refs, prompt in recorder.requests if k == "style_sheet"]
    for refs, prompt in style_reqs:
        assert len(refs) == 1
        assert "combined reference sheet" in prompt
