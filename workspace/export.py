"""Headless batch PNG (--export-png) and single-folio CLI render (--cli-render)."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional


def probe_export(export_exe: Path, sample_qet: Path | None = None) -> Dict[str, Any]:
    flags = ["--export-png", "--export-pdf", "--info"]
    out: Dict[str, bool] = {}
    notes: List[str] = []
    if not export_exe.is_file():
        return {"exists": False, "headless_export": out, "notes": ["export binary not found"]}
    with tempfile.TemporaryDirectory(prefix="qet_probe_") as tmp:
        td = Path(tmp)
        for flag in flags:
            if not sample_qet or not sample_qet.is_file():
                out[flag] = False
                continue
            if flag == "--info":
                cmd = [str(export_exe), flag, str(sample_qet), str(td / "info.json")]
            elif flag == "--export-pdf":
                cmd = [str(export_exe), flag, str(sample_qet), str(td / "out.pdf")]
            else:
                dest = td / "png"
                dest.mkdir(parents=True, exist_ok=True)
                cmd = [str(export_exe), flag, str(sample_qet), str(dest)]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                produced = bool(list(td.rglob("*.png"))) if flag == "--export-png" else proc.returncode == 0
                out[flag] = proc.returncode == 0 and produced
                if not out[flag]:
                    notes.append(f"{flag}: exit={proc.returncode} produced={produced}")
            except subprocess.TimeoutExpired:
                out[flag] = False
                notes.append(f"{flag}: timeout")
    return {
        "exists": True,
        "export_executable": str(export_exe),
        "headless_export": out,
        "notes": notes,
    }


def export_png_batch(export_exe: Path, qet_path: Path, output_dir: Path) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    png_dir = output_dir / "png"
    png_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(export_exe), "--export-png", str(qet_path), str(png_dir)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    files = sorted(png_dir.rglob("*.png"), key=lambda p: p.name.lower())
    return {
        "ok": proc.returncode == 0 and bool(files),
        "mode": "headless_export_png",
        "command": cmd,
        "exit_code": proc.returncode,
        "stdout": (proc.stdout or "").strip()[:2000],
        "stderr": (proc.stderr or "").strip()[:2000],
        "output_dir": str(output_dir),
        "files": [str(p) for p in files],
    }


def export_folio_cli(
    gui_exe: Path,
    qet_path: Path,
    out_png: Path,
    *,
    folio: int = 0,
    width: int = 1400,
) -> Dict[str, Any]:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(gui_exe),
        "--cli-render",
        str(qet_path),
        "--out",
        str(out_png),
        "--folio",
        str(folio),
        "--width",
        str(width),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        payload = {"ok": False, "parse_error": True, "stdout": (proc.stdout or "")[:500]}
    ok = payload.get("ok", False) and out_png.is_file()
    return {
        "ok": ok,
        "mode": "cli_render",
        "command": cmd,
        "exit_code": proc.returncode,
        "cli": payload,
        "png_path": str(out_png.resolve()) if ok else None,
    }


def pick_folio_png(files: List[Path], *, page_index: int) -> Optional[Path]:
    images = sorted(files, key=lambda p: p.name.lower())
    if not images:
        return None
    if 0 <= page_index < len(images):
        return images[page_index]
    return images[-1]
