"""Graceful local server restart support for `fasttexture ui`.

A detached stdlib helper waits for the old listener to close, starts a fresh
`python -m fasttexture ui` with the same host/port/cwd/environment, and logs
to `<workspace>/server.log`. No shell is used.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import Any

from .core.workspace import workspace_root

_STATE: dict[str, Any] = {}
_SHUTDOWN = threading.Event()
_HELPER = r"""
import os, socket, subprocess, sys, time
host, port, cwd = sys.argv[1], int(sys.argv[2]), sys.argv[3]
probe = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
deadline = time.time() + 25.0
while time.time() < deadline:
    s = socket.socket()
    s.settimeout(0.25)
    try:
        s.connect((probe, port))
        s.close()
        time.sleep(0.25)
    except OSError:
        s.close()
        break
else:
    sys.exit(1)
time.sleep(0.35)
cmd = [sys.executable, "-m", "fasttexture", "ui", "--host", host, "--port", str(port)]
kw = {"cwd": cwd, "env": os.environ.copy(), "stdin": subprocess.DEVNULL,
      "stdout": sys.stdout, "stderr": sys.stderr}
if os.name == "nt":
    kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
else:
    kw["start_new_session"] = True
subprocess.Popen(cmd, **kw)
"""


def configure_restart(server: Any, host: str, port: int) -> None:
    _STATE.update({"server": server, "host": host, "port": int(port), "cwd": os.getcwd()})
    _SHUTDOWN.clear()


def shutdown_requested() -> bool:
    return _SHUTDOWN.is_set()


def restart_supported() -> bool:
    return _STATE.get("server") is not None


def request_restart() -> bool:
    """Spawn a detached relaunch helper and ask uvicorn to exit gracefully."""
    server = _STATE.get("server")
    if server is None:
        return False
    host = str(_STATE.get("host") or "127.0.0.1")
    port = int(_STATE.get("port") or 8765)
    cwd = str(_STATE.get("cwd") or os.getcwd())
    _SHUTDOWN.set()  # tells active SSE streams to close cleanly

    log_path = workspace_root() / "server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fp = open(log_path, "a", encoding="utf-8")  # noqa: SIM115
    kw: dict[str, Any] = {
        "cwd": cwd,
        "env": os.environ.copy(),
        "stdin": subprocess.DEVNULL,
        "stdout": log_fp,
        "stderr": subprocess.STDOUT,
        "close_fds": True,
    }
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(
            [sys.executable, "-c", _HELPER, host, str(port), cwd], **kw
        )
    finally:
        log_fp.close()

    def _stop() -> None:
        try:
            server.should_exit = True
        except Exception:  # pragma: no cover - defensive shutdown
            pass

    threading.Timer(0.7, _stop).start()
    return True
