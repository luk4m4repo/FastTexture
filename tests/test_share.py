"""Share export: no secrets, no absolute local paths, static bundle intact."""
from __future__ import annotations

import json
from pathlib import Path

from conftest import small_settings

from fasttexture.core.schemas import RunState
from fasttexture.pipeline.controller import RunController, create_run
from fasttexture.pipeline.share import sanitize_for_share

SECRET = "sk-abcSUPERSECRET12345"
PRIVATE_PATH = "C:\\Users\\PrivatePerson\\projects\\secret_mesh.obj"


def test_sanitize_for_share_strips_secrets_and_paths(workspace: Path):
    from fasttexture.core.schemas import AssetInfo, RunDoc

    doc = RunDoc(
        run_id="2026-01-01_test",
        name="test",
        asset=AssetInfo(name="test", mesh_path="inputs/m.obj"),
        errors=[
            {"stage": "image", "message": f"request failed key={SECRET} at {PRIVATE_PATH}"},
            {"stage": "auth", "message": f"Authorization: Bearer {SECRET}",
             "api_key": SECRET},
        ],
        logs=[{"at": "t", "level": "info", "message": f"loaded {PRIVATE_PATH}"}],
    )
    doc.logs.append({"at": "t", "level": "info", "message": f"path {workspace}/runs/x/run.json"})
    cleaned = sanitize_for_share(doc, workspace / "runs" / "x", workspace)
    text = json.dumps(cleaned, ensure_ascii=False)
    assert SECRET not in text
    assert "PrivatePerson" not in text
    assert str(workspace) not in text
    # structure survives
    assert cleaned["run_id"] == "2026-01-01_test"
    assert len(cleaned["errors"]) == 2
    assert cleaned["errors"][0]["stage"] == "image"


def test_share_bundle_is_sanitized_and_complete(workspace: Path, sample_assets):
    mesh_rel, refs = sample_assets
    run_id = create_run(workspace, name="share_me", mesh_path=mesh_rel,
                        reference_paths=refs, provider="demo",
                        auto_approve=True, views=6, settings=small_settings())
    ctrl = RunController(run_id)
    for _ in range(80):
        doc = ctrl.load()
        if doc.state == RunState.DONE:
            break
        ctrl.action("next")
    assert ctrl.load().state == RunState.DONE

    # inject hostile content as a provider error might carry
    doc = ctrl.load()
    doc.errors.append({"stage": "image:view:front",
                       "message": f"HTTP 401 key={SECRET} path={PRIVATE_PATH}"})
    doc.logs.append({"at": "t", "level": "error",
                     "message": f"crash in {workspace}"})
    ctrl.store.save(doc, emit=False)

    ctrl.action("share")
    share = ctrl.dir / "share"

    # bundle structure
    assert (share / "index.html").exists()
    assert (share / "share_data.json").exists()
    assert (share / "run.json").exists()
    assert (share / "manifest.md").exists()
    assert (share / "serve.py").exists()
    assert (share / "README.txt").exists()
    assert (share / "assets" / "preview.glb").exists()
    assert list((share / "assets" / "textures").glob("*.png"))
    assert list((share / "assets" / "views").glob("*.png"))

    # no secrets / absolute paths anywhere in exported text artifacts
    for name in ("share_data.json", "run.json", "index.html", "manifest.md",
                 "README.txt", "serve.py"):
        text = (share / name).read_text(encoding="utf-8", errors="replace")
        assert SECRET not in text, f"secret leaked into {name}"
        assert "PrivatePerson" not in text, f"private path leaked into {name}"
        assert str(workspace) not in text, f"workspace path leaked into {name}"
        assert "AIza" not in text

    # sanitized run data keeps its structure (relative paths only)
    data = json.loads((share / "share_data.json").read_text(encoding="utf-8"))
    assert data["run_id"] == run_id
    assert data["bakes"], "bake history should be exported"
    for rel in _iter_strings(data.get("asset", {}).values()):
        assert not rel.startswith("/") and ":\\" not in rel

    # index.html references only relative assets
    html = (share / "index.html").read_text(encoding="utf-8")
    assert "assets/preview.glb" in html or "preview.glb" in html
    assert "http://" not in html.replace("http://127.0.0.1", "").replace(
        "http://www.w3.org", "")


def _iter_strings(values):
    for v in values:
        if isinstance(v, str):
            yield v
