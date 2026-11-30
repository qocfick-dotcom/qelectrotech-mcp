"""Launch QElectroTech GUI and keep it in sync after external .qet edits."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from workspace.env import gui_binary


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _rpc():
    root = _repo_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from qet_rpc import ping as rpc_ping, reload_project as rpc_reload
    return rpc_ping, rpc_reload


def gui_auto_open_enabled() -> bool:
    raw = os.environ.get("QET_GUI_AUTO_OPEN", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def launch_timeout_s() -> float:
    return float(os.environ.get("QET_GUI_LAUNCH_TIMEOUT", "45"))


def ping_gui() -> Dict[str, Any]:
    try:
        ping_fn, _ = _rpc()
        result = ping_fn()
        if isinstance(result, dict):
            return {"ok": True, **result}
        return {"ok": True, "result": result}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def launch_gui(qet_path: Path, *, open_project: bool = True) -> Dict[str, Any]:
    exe = gui_binary()
    if not exe.is_file():
        return {"ok": False, "error": f"QET_BINARY not found: {exe}"}
    qet = Path(qet_path).resolve()
    if not qet.is_file():
        return {"ok": False, "error": f"project not found: {qet}"}

    kwargs: Dict[str, Any] = {
        "cwd": str(qet.parent),
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )

    args = [str(exe), str(qet)] if open_project else [str(exe)]
    proc = subprocess.Popen(args, **kwargs)
    return {
        "ok": True,
        "action": "launched",
        "pid": proc.pid,
        "binary": str(exe),
        "qet_path": str(qet),
        "project_argument": open_project,
    }


def ensure_gui_project(
    qet_path: Path,
    *,
    timeout_s: Optional[float] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """If GUI RPC is online → reload project; else launch QET with the .qet file."""
    if not force and not gui_auto_open_enabled():
        return {"ok": False, "skipped": True, "reason": "QET_GUI_AUTO_OPEN disabled"}

    qet = Path(qet_path).resolve()
    timeout = timeout_s if timeout_s is not None else launch_timeout_s()
    _, reload_fn = _rpc()

    online = ping_gui()
    if online.get("ok"):
        try:
            reload_result = reload_fn(str(qet))
            return {
                "ok": True,
                "action": "reload",
                "ping": online,
                "reload": reload_result,
                "qet_path": str(qet),
            }
        except Exception as exc:
            return {
                "ok": False,
                "action": "reload_failed",
                "ping": online,
                "error": str(exc),
                "qet_path": str(qet),
            }

    # Start an empty GUI and let RPC perform the single authoritative open.
    # Passing the file on the command line and then reloading it through RPC
    # races QET's delayed startup file handling and can close the scene later.
    launch = launch_gui(qet, open_project=False)
    if not launch.get("ok"):
        return launch

    deadline = time.time() + timeout
    last_err = launch.get("error", "")
    while time.time() < deadline:
        time.sleep(0.5)
        online = ping_gui()
        if not online.get("ok"):
            last_err = online.get("error", last_err)
            continue
        try:
            reload_result = reload_fn(str(qet))
            return {
                "ok": True,
                "action": "launch_and_reload",
                "launch": launch,
                "ping": online,
                "reload": reload_result,
                "qet_path": str(qet),
                "wait_s": round(timeout - max(0, deadline - time.time()), 1),
            }
        except Exception as exc:
            return {
                "ok": True,
                "action": "launch_open",
                "launch": launch,
                "ping": online,
                "reload_error": str(exc),
                "qet_path": str(qet),
                "note": "GUI started with project path on command line",
            }

    return {
        "ok": True,
        "action": "launch_only",
        "launch": launch,
        "ping": {"ok": False, "error": last_err},
        "qet_path": str(qet),
        "note": "GUI process started; RPC not ready within timeout",
        "timeout_s": timeout,
    }
