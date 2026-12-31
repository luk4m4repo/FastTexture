"""In-process registry preventing concurrent actions on the same run.

Long stages (Blender conversion, geometry prep, PBR, bake) run in worker
threads so SSE can stream progress. This lock makes double-clicking Next or
starting another action while one is running return a clear 409 instead of
running duplicate work on the same run.
"""
from __future__ import annotations

import threading
import time
from typing import Any

_LOCK = threading.Lock()
_ACTIVE: dict[str, dict[str, Any]] = {}


def start_action(run_id: str, label: str, after: int = 0) -> bool:
    with _LOCK:
        if run_id in _ACTIVE:
            return False
        _ACTIVE[run_id] = {"action": label, "started_at": time.time(), "after": int(after)}
        return True


def finish_action(run_id: str) -> None:
    with _LOCK:
        _ACTIVE.pop(run_id, None)


def active_action(run_id: str) -> dict[str, Any] | None:
    with _LOCK:
        item = _ACTIVE.get(run_id)
        return dict(item) if item else None
