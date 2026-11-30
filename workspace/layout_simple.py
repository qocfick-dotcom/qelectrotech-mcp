"""Minimal layout gate: free-text overlap on one folio (no catalog dependency)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FRAME_MARGIN_Y = 60
DIAGRAM_WIDTH = 1020
CONTENT_Y_MAX = 680


def _plain_input_text(raw: str) -> str:
    if not raw:
        return ""
    if "<span" in raw:
        m = re.search(r"<span[^>]*>([^<]*)</span>", raw, flags=re.I)
        if m and m.group(1).strip():
            return m.group(1).strip()
    if "<" in raw and ">" in raw:
        text = re.sub(r"<[^>]+>", " ", raw)
        return re.sub(r"\s+", " ", text).strip()
    return raw.strip()


def estimate_input_bbox(inp: Dict[str, str]) -> Tuple[int, int, int, int]:
    x = int(inp.get("x", "0"))
    y = int(inp.get("y", "0"))
    rot = int(inp.get("rotation") or "0")
    text = _plain_input_text(inp.get("text") or "")
    char_w = 4.0 if any(ord(c) > 127 for c in text) else 3.5
    width = max(8.0, len(text) * char_w)
    height = 10.0
    if rot in (-90, 270):
        width, height = height, width
        return (x, y - int(height), x + int(width), y)
    return (x, y, x + int(width), y + int(height))


def _overlap(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def parse_diagram_texts(diagram: ET.Element) -> List[Dict[str, str]]:
    texts: List[Dict[str, str]] = []
    for inp in diagram.findall("./inputs/input"):
        texts.append(
            {
                "x": inp.get("x") or "0",
                "y": inp.get("y") or "0",
                "rotation": inp.get("rotation") or "0",
                "font": inp.get("font") or "",
                "text": inp.get("text") or "",
            }
        )
    return texts


def check_text_overlap(texts: List[Dict[str, str]]) -> Dict[str, Any]:
    parsed: List[Dict[str, Any]] = []
    for idx, inp in enumerate(texts):
        bbox = estimate_input_bbox(inp)
        parsed.append(
            {
                "index": idx,
                "text": _plain_input_text(inp.get("text") or "")[:48],
                "bbox": {"x1": bbox[0], "y1": bbox[1], "x2": bbox[2], "y2": bbox[3]},
            }
        )
    overlaps: List[Dict[str, Any]] = []
    for i, a in enumerate(parsed):
        ba = (a["bbox"]["x1"], a["bbox"]["y1"], a["bbox"]["x2"], a["bbox"]["y2"])
        area_a = max(1, (ba[2] - ba[0]) * (ba[3] - ba[1]))
        for b in parsed[i + 1 :]:
            bb = (b["bbox"]["x1"], b["bbox"]["y1"], b["bbox"]["x2"], b["bbox"]["y2"])
            if not _overlap(ba, bb):
                continue
            inter = (
                max(0, min(ba[2], bb[2]) - max(ba[0], bb[0]))
                * max(0, min(ba[3], bb[3]) - max(ba[1], bb[1]))
            )
            if inter / area_a > 0.35:
                overlaps.append({"a": a, "b": b})
    return {"ok": not overlaps, "text_count": len(parsed), "text_on_text": overlaps}


def folio_layout_gate(qet_path: Path, *, page_index: int) -> Dict[str, Any]:
    root = ET.parse(qet_path).getroot()
    diagrams = root.findall("diagram")
    if page_index < 0 or page_index >= len(diagrams):
        return {"ok": False, "error": f"page_index {page_index} out of range"}
    diagram = diagrams[page_index]
    title = diagram.get("title") or diagram.get("name") or f"Page-{page_index + 1}"
    text_check = check_text_overlap(parse_diagram_texts(diagram))
    issues: List[str] = []
    if text_check.get("text_on_text"):
        issues.append(f"text_on_text:{len(text_check['text_on_text'])}")
    return {
        "ok": not issues,
        "page_index": page_index,
        "folio_title": title,
        "issues": issues,
        "text_layout": text_check,
    }
