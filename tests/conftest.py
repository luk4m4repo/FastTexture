"""Shared fixtures: isolated workspace, small/fast run settings, counters."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fasttexture.core.schemas import BakeSettings, RunSettings  # noqa: E402
from fasttexture.core.workspace import ensure_workspace  # noqa: E402

_RESTORE_ENV = (
    "GEMINI_API_KEY", "OPENCODE_API_KEY", "FAL_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
    "FASTTEXTURE_CUSTOM_API_KEY", "FASTTEXTURE_CUSTOM_BASE_URL", "FASTTEXTURE_CUSTOM_MODEL",
    "FASTTEXTURE_CUSTOM_MODE", "FASTTEXTURE_API_TOKEN", "FASTTEXTURE_ENV_FILE",
    "FASTTEXTURE_HOME", "FASTTEXTURE_WORKSPACE", "FASTTEXTURE_BLENDER",
)


@pytest.fixture(autouse=True)
def _restore_provider_env():
    """Provider/settings tests mutate os.environ directly (as the app does at
    runtime); snapshot and restore so tests never leak configuration."""
    import os

    saved = {k: os.environ.get(k) for k in _RESTORE_ENV}
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture()
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated workspace; no provider keys in the environment."""
    ws = tmp_path / "ws"
    monkeypatch.setenv("FASTTEXTURE_WORKSPACE", str(ws))
    for key in ("GEMINI_API_KEY", "OPENCODE_API_KEY", "FAL_KEY",
                "OPENAI_API_KEY", "OPENROUTER_API_KEY",
                "FASTTEXTURE_CUSTOM_API_KEY", "FASTTEXTURE_CUSTOM_BASE_URL",
                "FASTTEXTURE_CUSTOM_MODEL", "FASTTEXTURE_CUSTOM_MODE",
                "FASTTEXTURE_API_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    return ensure_workspace(ws)


def small_settings(**overrides) -> RunSettings:
    """Fast settings: 6 views, 160px clay, 256px atlas."""
    base = RunSettings(
        provider="demo", pbr_provider="derived", views=6,
        clay_resolution=160, auto_approve=True,
        bake=BakeSettings(atlas_size=256, max_repair_views=2),
    )
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


@pytest.fixture()
def sample_assets(workspace: Path):
    from fasttexture.demo.sample import build_sample_assets

    mesh_rel, refs = build_sample_assets(workspace)
    return mesh_rel, refs


class CountingProvider:
    """Wraps any image provider and records every generate() call."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.calls: list[str] = []
        self.names: list[str] = []

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def paid(self) -> bool:
        return getattr(self.inner, "paid", False)

    def available(self) -> bool:
        return self.inner.available()

    def generate(self, req):
        self.calls.append(f"{self.inner.name}:{req.kind}:{req.view}")
        self.names.append(self.inner.name)
        return self.inner.generate(req)


@pytest.fixture()
def counting_demo() -> CountingProvider:
    from fasttexture.providers.image.demo import DemoImageProvider

    return CountingProvider(DemoImageProvider())
