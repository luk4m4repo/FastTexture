"""Workspace layout and path-jailing helpers.

The workspace root comes from ``FASTTEXTURE_WORKSPACE`` or ``~/.fasttexture``.
All file access in the backend must go through :func:`safe_join` so that no
API input can escape the workspace (traversal protection).
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from ..core.errors import PathJailError

ENV_WORKSPACE = "FASTTEXTURE_WORKSPACE"

# Run subfolders (contract from PROJECT_PLAN.md §6).
RUN_DIRS = (
    "inputs",
    "refs",
    "view_packets",
    "generated_views",
    "pbr_packets",
    "bake",
    "previews",
    "web_jobs",
    "package",
    "share",
    "jobs",
    "coverage",
)


def workspace_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the workspace root (explicit > env > ~/.fasttexture)."""
    raw = explicit or os.environ.get(ENV_WORKSPACE) or (Path.home() / ".fasttexture")
    root = Path(raw).expanduser().resolve()
    return root


def ensure_workspace(root: str | os.PathLike[str] | None = None) -> Path:
    ws = workspace_root(root)
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    (ws / "uploads").mkdir(parents=True, exist_ok=True)
    (ws / "inbox").mkdir(parents=True, exist_ok=True)
    return ws


def runs_dir(root: str | os.PathLike[str] | None = None) -> Path:
    d = workspace_root(root) / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_dir(run_id: str, root: str | os.PathLike[str] | None = None) -> Path:
    d = runs_dir(root) / _check_run_id(run_id)
    return d


def ensure_run_dir(run_id: str, root: str | os.PathLike[str] | None = None) -> Path:
    d = run_dir(run_id, root)
    for sub in RUN_DIRS:
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,127}$")


def _check_run_id(run_id: str) -> str:
    if not _RUN_ID_RE.match(run_id or ""):
        raise PathJailError(f"invalid run id: {run_id!r}")
    return run_id


def safe_join(base: str | os.PathLike[str], *parts: str) -> Path:
    """Join *parts* under *base* and verify the result stays inside *base*.

    Raises :class:`PathJailError` on traversal attempts, absolute parts,
    or symlinks resolving outside *base*.
    """
    base_path = Path(base).resolve()
    rel = "/".join(str(p) for p in parts)
    if rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
        raise PathJailError(f"absolute paths are not allowed: {rel!r}")
    candidate = (base_path / rel).resolve()
    try:
        candidate.relative_to(base_path)
    except ValueError as exc:  # pragma: no cover - exact message below
        raise PathJailError(f"path escapes workspace: {rel!r}") from exc
    return candidate


def is_inside(base: str | os.PathLike[str], path: str | os.PathLike[str]) -> bool:
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def rel_to(base: str | os.PathLike[str], path: str | os.PathLike[str]) -> str:
    """Relative POSIX path of *path* under *base* (falls back to the name)."""
    try:
        return Path(path).resolve().relative_to(Path(base).resolve()).as_posix()
    except ValueError:
        return Path(path).name


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    """Write a text file atomically (tmp file + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: str | os.PathLike[str], data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n")


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def sanitize_filename(name: str, fallback: str = "file") -> str:
    """Strip directories and dangerous characters from an uploaded filename."""
    name = Path(str(name)).name
    name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", name).strip(" .")
    if not name or name in {".", ".."}:
        name = fallback
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 120 - len(ext) - 1] + dot + ext) if dot else name[:120]
    return name
