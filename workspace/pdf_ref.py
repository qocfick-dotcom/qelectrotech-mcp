"""PDF reference: render page to PNG + structural text/column analysis."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

STRIP_NAMES = ("L1", "L2", "L3", "N", "PE")


def resolve_project_pdf(project_dir: Path, meta: Dict[str, Any]) -> Optional[Path]:
    """Resolve OP20 PDF path from project.yaml (sources / paths)."""
    candidates: List[str] = []
    sources = meta.get("sources") or {}
    paths = meta.get("paths") or {}
    for key in ("pdf_reference", "reference_pdf", "op20_pdf"):
        if sources.get(key):
            candidates.append(str(sources[key]))
        if paths.get(key):
            candidates.append(str(paths[key]))
    for rel in candidates:
        p = project_dir / rel.replace("\\", "/")
        if p.is_file():
            return p
    docs = project_dir / "docs"
    if docs.is_dir():
        for pat in ("*OP20*.pdf", "*op20*.pdf"):
            hits = sorted(docs.glob(pat))
            if hits:
                return hits[0]
    return None


def pdf_page_index(pdf_page_1based: int) -> int:
    """project.yaml pdf_page is 1-based document page number."""
    return max(0, int(pdf_page_1based) - 1)


def render_pdf_page(
    pdf_path: Path,
    *,
    pdf_page: int,
    output_png: Path,
    dpi: int = 240,
) -> Dict[str, Any]:
    """Rasterize one PDF page to PNG for LLM side-by-side comparison."""
    try:
        import fitz
    except ImportError as exc:
        return {"ok": False, "error": f"pymupdf required: {exc}"}

    if not pdf_path.is_file():
        return {"ok": False, "error": f"PDF not found: {pdf_path}"}

    output_png.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(str(pdf_path))
    idx = pdf_page_index(pdf_page)
    if idx >= len(doc):
        return {"ok": False, "error": f"PDF page {pdf_page} out of range (pages={len(doc)})"}

    page = doc[idx]
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    pix.save(str(output_png))
    return {
        "ok": True,
        "pdf_path": str(pdf_path),
        "pdf_page": pdf_page,
        "page_index": idx,
        "dpi": dpi,
        "png_path": str(output_png.resolve()),
        "size": [pix.width, pix.height],
    }


def _cluster_columns(xs: Sequence[float], *, gap: float = 40.0) -> List[List[float]]:
    if not xs:
        return []
    sorted_xs = sorted(xs)
    groups: List[List[float]] = [[sorted_xs[0]]]
    for x in sorted_xs[1:]:
        if x - groups[-1][-1] <= gap:
            groups[-1].append(x)
        else:
            groups.append([x])
    return groups


def analyze_pdf_page(
    pdf_path: Path,
    *,
    pdf_page: int,
    qet_x_scale: float = 1020 / 1191,
) -> Dict[str, Any]:
    """
    Extract text spans and terminal-strip column structure from a PDF page.

    Returns diagram-space hints (QET X scale) for strip folios (p19–p20 style).
    """
    try:
        import fitz
    except ImportError as exc:
        return {"ok": False, "error": f"pymupdf required: {exc}"}

    if not pdf_path.is_file():
        return {"ok": False, "error": f"PDF not found: {pdf_path}"}

    doc = fitz.open(str(pdf_path))
    idx = pdf_page_index(pdf_page)
    if idx >= len(doc):
        return {"ok": False, "error": f"PDF page {pdf_page} out of range"}

    page = doc[idx]
    spans: List[Dict[str, Any]] = []
    for block in page.get_text("dict").get("blocks") or []:
        for line in block.get("lines") or []:
            for span in line.get("spans") or []:
                text = str(span.get("text") or "").strip()
                if not text:
                    continue
                x0, y0, x1, y1 = span.get("bbox") or (0, 0, 0, 0)
                spans.append(
                    {
                        "text": text,
                        "pdf_x": round((x0 + x1) / 2, 1),
                        "pdf_y": round((y0 + y1) / 2, 1),
                        "qet_x": int(round(((x0 + x1) / 2) * qet_x_scale)),
                        "rotation": _guess_rotation(span),
                    }
                )

    strip_labels = [s for s in spans if re.match(r"^(L[123]|N|PE)\s*/", s["text"])]
    strip_columns: List[Dict[str, Any]] = []
    for name in STRIP_NAMES:
        hits = [s for s in strip_labels if s["text"].startswith(name)]
        if hits:
            strip_columns.append(
                {
                    "name": name,
                    "pdf_x": hits[0]["pdf_x"],
                    "qet_x": hits[0]["qet_x"],
                    "label": hits[0]["text"],
                }
            )

    terminal_xs = [
        s["pdf_x"]
        for s in spans
        if re.match(r"^[-/]", s["text"]) or re.search(r"\.[0-9]+[AB]\b", s["text"])
    ]
    col_groups = _cluster_columns(terminal_xs)
    bus_y_candidates = [s["pdf_y"] for s in spans if re.match(r"^(L[123]|N|PE)\s*/", s["text"])]

    return {
        "ok": True,
        "pdf_path": str(pdf_path),
        "pdf_page": pdf_page,
        "span_count": len(spans),
        "spans_sample": spans[:40],
        "strip_columns": strip_columns,
        "column_count": len(strip_columns) or len(col_groups),
        "terminal_column_groups": [
            {
                "center_pdf_x": round(sum(g) / len(g), 1),
                "center_qet_x": int(round((sum(g) / len(g)) * qet_x_scale)),
                "count": len(g),
            }
            for g in col_groups
        ],
        "bus_y_pdf_estimate": round(sum(bus_y_candidates) / len(bus_y_candidates), 1)
        if bus_y_candidates
        else None,
        "notes": (
            "strip_columns: L1|L2|L3|N|PE side-by-side layout; "
            "use with QET golden X + band Y rules"
        ),
    }


def _guess_rotation(span: Dict[str, Any]) -> int:
    """Best-effort: vertical text in PDF often has tall bbox."""
    x0, y0, x1, y1 = span.get("bbox") or (0, 0, 0, 0)
    w, h = abs(x1 - x0), abs(y1 - y0)
    if h > w * 2.5 and len(str(span.get("text") or "")) > 4:
        return -90
    return 0


def prepare_pdf_reference(
    *,
    project_dir: Path,
    meta: Dict[str, Any],
    pdf_page: int,
    workspace_root: Path,
    dpi: int = 240,
) -> Dict[str, Any]:
    """Render PDF page + structure analysis into knowledge/runs/."""
    pdf_path = resolve_project_pdf(project_dir, meta)
    if not pdf_path:
        return {"ok": False, "error": "project PDF not found (sources.pdf_reference)"}

    run_dir = workspace_root / "knowledge" / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    png_path = run_dir / f"_pdf_p{pdf_page}_ref.png"
    render = render_pdf_page(pdf_path, pdf_page=pdf_page, output_png=png_path, dpi=dpi)
    structure = analyze_pdf_page(pdf_path, pdf_page=pdf_page)
    result = {
        "ok": render.get("ok") and structure.get("ok"),
        "pdf_path": str(pdf_path),
        "pdf_page": pdf_page,
        "render": render,
        "structure": structure,
        "reference_png": render.get("png_path"),
    }
    import json

    artifact = run_dir / f"_pdf_p{pdf_page}_analysis.json"
    artifact.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["analysis_artifact"] = str(artifact)
    return result
