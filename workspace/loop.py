"""Closed-loop: export folio PNG → PDF ref → layout gate → LLM compare package."""
from __future__ import annotations

import json
import shutil
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from workspace.env import (
    default_project_dir,
    export_binary,
    gui_binary,
    knowledge_runs_dir,
    workspace_root,
)
from workspace.export import (
    export_folio_cli,
    export_png_batch,
    pick_folio_png,
    probe_export,
)
from workspace.knowledge import KnowledgeStore
from workspace.layout_simple import folio_layout_gate
from workspace.llm_review import prepare_llm_review, save_review_artifact
from workspace.pdf_ref import analyze_pdf_page, prepare_pdf_reference, render_pdf_page
from workspace.visual import analyze_render_image


def _folio_title(qet_path: Path, page_index: int) -> str:
    root = ET.parse(qet_path).getroot()
    diagrams = root.findall("diagram")
    if 0 <= page_index < len(diagrams):
        return diagrams[page_index].get("title") or f"folio-{page_index}"
    return f"folio-{page_index}"


def _export_folio_image(
    qet_path: Path,
    *,
    folio_index: int,
    runs_dir: Path,
    screenshot_path: Optional[Path] = None,
) -> Dict[str, Any]:
    if screenshot_path and screenshot_path.is_file():
        dest = runs_dir / "_latest.png"
        shutil.copy2(screenshot_path, dest)
        return {"ok": True, "mode": "screenshot", "png_path": str(dest), "source": str(screenshot_path)}

    exp = export_binary()
    gui = gui_binary()
    render_dir = runs_dir / "_render"
    if render_dir.exists():
        shutil.rmtree(render_dir, ignore_errors=True)
    render_dir.mkdir(parents=True, exist_ok=True)

    caps = probe_export(exp, qet_path)
    if caps.get("headless_export", {}).get("--export-png"):
        batch = export_png_batch(exp, qet_path, render_dir)
        if batch.get("ok"):
            picked = pick_folio_png([Path(p) for p in batch["files"]], page_index=folio_index)
            if picked:
                dest = runs_dir / "_latest.png"
                shutil.copy2(picked, dest)
                return {**batch, "png_path": str(dest), "picked": str(picked)}

    out_png = runs_dir / "_latest.png"
    cli = export_folio_cli(gui, qet_path, out_png, folio=folio_index)
    if cli.get("ok"):
        return cli
    return {
        "ok": False,
        "error": "export failed — open QET GUI or set QET_EXPORT_BINARY to nightly build",
        "headless": caps,
        "cli": cli,
    }


def run_compare_loop(
    *,
    qet_path: Path,
    folio_index: int = 0,
    pdf_page: Optional[int] = None,
    pdf_path: Optional[Path] = None,
    project_code: str = "DEMO001",
    project_dir: Optional[Path] = None,
    screenshot_path: Optional[Path] = None,
    include_pdf: bool = True,
    folio_key: str = "",
) -> Dict[str, Any]:
    ws = workspace_root()
    runs = knowledge_runs_dir()
    store = KnowledgeStore(ws)
    proj_dir = project_dir or default_project_dir(project_code)
    title = _folio_title(qet_path, folio_index)

    report: Dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "project_code": project_code,
        "qet_path": str(qet_path),
        "folio_index": folio_index,
        "folio_title": title,
        "folio_key": folio_key,
        "pdf_page": pdf_page,
        "steps": [],
    }

    export_info = _export_folio_image(
        qet_path,
        folio_index=folio_index,
        runs_dir=runs,
        screenshot_path=screenshot_path,
    )
    report["export"] = export_info
    report["steps"].append("export")
    image_path = Path(export_info["png_path"]) if export_info.get("png_path") else None

    gate = folio_layout_gate(qet_path, page_index=folio_index)
    report["layout_gate"] = gate
    report["steps"].append("layout_gate")

    ref_png: Optional[Path] = None
    if include_pdf and pdf_page:
        meta: Dict[str, Any] = {}
        meta_path = proj_dir / "project.yaml"
        if meta_path.is_file():
            import yaml

            meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) or {}
        if pdf_path and pdf_path.is_file():
            ref_out = runs / f"_pdf_p{pdf_page}_ref.png"
            render = render_pdf_page(pdf_path, pdf_page=pdf_page, output_png=ref_out)
            structure = analyze_pdf_page(pdf_path, pdf_page=pdf_page)
            report["pdf_reference"] = {
                "ok": render.get("ok") and structure.get("ok"),
                "render": render,
                "structure": structure,
                "reference_png": render.get("png_path"),
            }
            if render.get("png_path"):
                ref_png = Path(str(render["png_path"]))
        else:
            pdf_ref = prepare_pdf_reference(
                project_dir=proj_dir,
                meta=meta,
                pdf_page=pdf_page,
                workspace_root=ws,
            )
            report["pdf_reference"] = pdf_ref
            if pdf_ref.get("reference_png"):
                ref_png = Path(str(pdf_ref["reference_png"]))
        report["steps"].append("pdf_reference")

    if not image_path or not image_path.is_file():
        report["verdict"] = "fail_export"
        report["agent_vision"] = {"required": False, "reason": "no PNG"}
        report["knowledge_report"] = str(store.record_run(report))
        return report

    pixel = analyze_render_image(
        image_path,
        include_wire_geometry=export_info.get("mode") != "screenshot",
    )
    report["pixel_visual"] = pixel
    report["steps"].append("pixel_visual")

    extra_lines = [
        f"layout_gate ok={gate.get('ok')} issues={gate.get('issues')}",
        f"pixel verdict={pixel.get('verdict')} issues={pixel.get('issues')}",
    ]
    if report.get("pdf_reference", {}).get("structure", {}).get("strip_columns"):
        cols = report["pdf_reference"]["structure"]["strip_columns"]
        extra_lines.append("PDF columns: " + ", ".join(f"{c['name']}@{c.get('qet_x')}" for c in cols))
    if not gate.get("ok"):
        extra_lines.append(f"layout_gate issues: {gate.get('issues')}")
    if pixel.get("verdict") == "fail" and export_info.get("mode") != "screenshot":
        extra_lines.append(f"pixel issues: {pixel.get('issues')}")

    llm = prepare_llm_review(
        image_path,
        reference_image_path=ref_png,
        project_code=project_code,
        folio_title=title,
        folio_key=folio_key,
        pdf_page=pdf_page,
        extra_context="\n".join(extra_lines),
    )
    save_review_artifact(ws, llm)
    report["llm_review"] = llm
    report["steps"].append("llm_review")

    verdict = "pending_llm_review" if image_path.is_file() else "fail_export"

    report["verdict"] = verdict
    report["agent_vision"] = {
        "required": verdict == "pending_llm_review",
        "read_image_path": str(image_path.resolve()),
        "reference_image_path": llm.get("reference_image_path"),
        "review_artifact": llm.get("review_artifact"),
        "review_prompt": llm.get("review_prompt"),
        "instructions": llm.get("agent_instructions"),
        "then_call": "qet_record_visual_verdict",
    }
    report["knowledge_report"] = str(store.record_run(report))
    return report
