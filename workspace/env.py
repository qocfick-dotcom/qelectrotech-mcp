"""Workspace paths from environment (configurable local layout)."""
from __future__ import annotations

import os
from pathlib import Path

_PKG = Path(__file__).resolve().parent
REPO = _PKG.parent


def workspace_root() -> Path:
    return Path(os.environ.get("QET_WORKSPACE_ROOT", str(REPO / "_local")))


def gui_binary() -> Path:
    return Path(
        os.environ.get(
            "QET_BINARY",
            REPO.parent / "QET-qeletrotech/build/qelectrotech.app/Contents/MacOS/qelectrotech",
        )
    )


def export_binary() -> Path:
    raw = os.environ.get("QET_EXPORT_BINARY", "").strip()
    if raw:
        return Path(raw)
    nightly = workspace_root() / "tools" / "QElectroTech-0.100.1-dev" / "bin" / "QElectroTech.exe"
    if nightly.is_file():
        return nightly
    return gui_binary()


def knowledge_runs_dir() -> Path:
    d = workspace_root() / "knowledge" / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resolve_project_pdf(project_dir: Path) -> Path | None:
    import yaml

    meta_path = project_dir / "project.yaml"
    if not meta_path.is_file():
        return None
    meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) or {}
    for block in (meta.get("sources") or {}, meta.get("paths") or {}):
        rel = block.get("pdf_reference")
        if rel:
            p = project_dir / str(rel).replace("\\", "/")
            if p.is_file():
                return p
    docs = project_dir / "docs"
    if docs.is_dir():
        for hit in sorted(docs.glob("*.pdf")):
            return hit
    return None


def default_project_dir(code: str = "DEMO001") -> Path:
    return workspace_root() / "projects" / code
