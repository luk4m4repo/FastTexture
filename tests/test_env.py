"""Local .env loading: only known keys, no overriding exported env by default."""
from __future__ import annotations

from pathlib import Path

from fasttexture.env import load_env


def _isolate_home(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("FASTTEXTURE_WORKSPACE", raising=False)


def test_load_env_from_explicit_file(tmp_path: Path, monkeypatch):
    _isolate_home(tmp_path, monkeypatch)
    for key in ("OPENCODE_API_KEY", "GEMINI_API_KEY", "FAL_KEY", "FASTTEXTURE_GEMINI_MODEL"):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# local secrets\n"
        "OPENCODE_API_KEY=oc_test_value\n"
        "GEMINI_API_KEY='gem-string'\n"
        "FAL_KEY=unused\n"
        "UNRELATED_SECRET=ignored\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FASTTEXTURE_ENV_FILE", str(env_file))

    loaded = load_env()
    assert env_file.resolve() in loaded

    import os

    assert os.environ["OPENCODE_API_KEY"] == "oc_test_value"
    assert os.environ["GEMINI_API_KEY"] == "gem-string"
    assert os.environ["FAL_KEY"] == "unused"
    assert "UNRELATED_SECRET" not in os.environ


def test_existing_environment_wins_without_override(tmp_path: Path, monkeypatch):
    import os

    _isolate_home(tmp_path, monkeypatch)
    monkeypatch.setenv("OPENCODE_API_KEY", "from-shell")
    env_file = tmp_path / ".env"
    env_file.write_text("OPENCODE_API_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setenv("FASTTEXTURE_ENV_FILE", str(env_file))
    load_env()
    assert os.environ["OPENCODE_API_KEY"] == "from-shell"
    load_env(override=True)
    assert os.environ["OPENCODE_API_KEY"] == "from-file"
