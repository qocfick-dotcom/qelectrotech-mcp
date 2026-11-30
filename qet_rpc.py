"""Thin JSON-RPC client for QElectroTech GUI RPC (QLocalServer)."""
from __future__ import annotations

import json
import os
import sys
from typing import Any

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

DEFAULT_SERVER = os.environ.get("QET_RPC_SERVER", "qelectrotech-mcp")


def _win32_send(server_name: str, payload: bytes, timeout_ms: int = 5000) -> bytes:
    kernel32 = ctypes.windll.kernel32
    pipe_path = rf"\\.\pipe\{server_name}"
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    ERROR_MORE_DATA = 234
    ERROR_BROKEN_PIPE = 109
    ERROR_NO_DATA = 232

    kernel32.CreateFileW.restype = wintypes.HANDLE
    if not kernel32.WaitNamedPipeW(pipe_path, int(timeout_ms)):
        raise ConnectionError(f"QET RPC pipe not available: {pipe_path}")

    handle = kernel32.CreateFileW(
        pipe_path,
        GENERIC_READ | GENERIC_WRITE,
        0,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise ConnectionError(f"QET RPC pipe not available: {pipe_path}")

    try:
        written = wintypes.DWORD(0)
        ok = kernel32.WriteFile(
            handle, payload, len(payload), ctypes.byref(written), None)
        if not ok:
            raise OSError("WriteFile failed on QET RPC pipe")

        chunks = []
        while True:
            buf = ctypes.create_string_buffer(65536)
            read = wintypes.DWORD(0)
            ok = kernel32.ReadFile(
                handle, buf, len(buf), ctypes.byref(read), None)
            chunks.append(buf.raw[: read.value])
            if ok:
                # QLocalServer may use a byte-mode pipe: a successful
                # 64 KiB read does not mean the JSON message is complete.
                try:
                    json.loads(b"".join(chunks).decode("utf-8"))
                    break
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
            error = kernel32.GetLastError()
            if error in (ERROR_BROKEN_PIPE, ERROR_NO_DATA):
                break
            if error != ERROR_MORE_DATA:
                raise OSError("ReadFile failed on QET RPC pipe")
        return b"".join(chunks)
    finally:
        kernel32.CloseHandle(handle)


def _qt_local_send(server_name: str, payload: bytes, timeout_ms: int = 5000) -> bytes:
    """Best-effort Qt QLocalSocket framing on non-Windows (not used on win32)."""
    raise NotImplementedError("QLocalSocket RPC client is only implemented on Windows")


def call(method: str, params: dict | None = None, *,
         server: str = DEFAULT_SERVER,
         request_id: int = 1,
         timeout_ms: int = 5000) -> Any:
    req = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": params or {},
    }
    payload = json.dumps(req, ensure_ascii=False).encode("utf-8")

    if sys.platform == "win32":
        raw = _win32_send(server, payload, timeout_ms=timeout_ms)
    else:
        raw = _qt_local_send(server, payload, timeout_ms=timeout_ms)

    doc = json.loads(raw.decode("utf-8"))
    if "error" in doc:
        err = doc["error"]
        raise RuntimeError(err.get("message", str(err)))
    return doc.get("result")


def ping(server: str = DEFAULT_SERVER) -> dict:
    return call("app.ping", server=server)


def reload_project(path: str, server: str = DEFAULT_SERVER) -> dict:
    return call("project.reload", {"path": str(path)}, server=server)


def scene_snapshot(folio: int = 0, path: str = "",
                   server: str = DEFAULT_SERVER) -> dict:
    """Request final GUI scene geometry when supported by the QET fork."""
    params = {"folio": int(folio)}
    if path:
        params["path"] = str(path)
    return call("scene.snapshot", params, server=server)
