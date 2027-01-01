"""Workspace folder setting: config stays in control home, runs can move."""
from __future__ import annotations

from pathlib import Path

from fasttexture import settings_store
from fasttexture.core.workspace import workspace_root


def test_workspace_folder_can_change_and_migrate(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("FASTTEXTURE_HOME", str(home))
    monkeypatch.delenv("FASTTEXTURE_WORKSPACE", raising=False)
    monkeypatch.delenv("FASTTEXTURE_ENV_FILE", raising=False)

    # default workspace == control home
    assert workspace_root() == home.resolve()
    run_file = home / "runs" / "r1" / "run.json"
    run_file.parent.mkdir(parents=True)
    run_file.write_text("{}", encoding="utf-8")
    (home / ".env").write_text("OPENCODE_API_KEY=keepme\n", encoding="utf-8")

    new_ws = tmp_path / "new_runs"
    res = settings_store.update_settings({
        "workspace_dir": str(new_ws),
        "migrate_workspace": True,
    })
    assert res["workspace"] == str(new_ws.resolve())
    assert res["workspace_source"] == "config"
    assert res["workspace_changed"]["changed"] is True
    assert res["workspace_changed"]["copied"]["runs"] == 1
    assert (new_ws / "runs" / "r1" / "run.json").is_file()
    # keys stay in the app config home, not in the moved workspace
    assert Path(res["env_file"]) == (home / ".env").resolve()
    assert not (new_ws / ".env").exists()
    assert workspace_root() == new_ws.resolve()

    # reset to default
    res2 = settings_store.update_settings({"workspace_dir": "", "migrate_workspace": False})
    assert res2["workspace"] == str(home.resolve())
    assert res2["workspace_source"] == "config"


def test_workspace_change_rejected_when_env_pinned(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    pinned = tmp_path / "pinned"
    pinned.mkdir()
    monkeypatch.setenv("FASTTEXTURE_HOME", str(home))
    monkeypatch.setenv("FASTTEXTURE_WORKSPACE", str(pinned))
    res = settings_store.read_public_settings()
    assert res["workspace_locked"] is True
    assert res["workspace_source"] == "env"
    try:
        settings_store.update_settings({"workspace_dir": str(tmp_path / "other")})
    except Exception as exc:  # noqa: BLE001
        assert "FASTTEXTURE_WORKSPACE" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected workspace change to be rejected")
