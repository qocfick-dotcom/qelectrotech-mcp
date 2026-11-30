from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def scale_wire_lanes_to_image(
    wire_lane_xs: List[int], image_path: Path
) -> List[int]:
    """Map diagram-space wire lane X coords to export PNG pixel X."""
    DIAGRAM_WIDTH = 1020
    try:
        from PIL import Image
    except ImportError:
        return wire_lane_xs
    if not wire_lane_xs or not image_path.is_file():
        return wire_lane_xs
    img = Image.open(image_path)
    w, _ = img.size
    x0, _, x1, _ = _schematic_crop(w, img.size[1])
    scale = (x1 - x0) / max(DIAGRAM_WIDTH, 1)
    return [int(x0 + x * scale) for x in wire_lane_xs]


def analyze_wire_geometry(
    image_path: Path,
    *,
    max_corner_pixels: int = 120,
    max_horizontal_jogs: int = 40,
    wire_lane_xs: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """
    Detect non-vertical red conductor strokes (jogs / stair-steps) in a render or GUI screenshot.

    Uses corner-pixel counting on red strokes: straight vertical runs have few H+V junctions;
    misaligned auto-routing produces many short horizontal segments.
    """
    try:
        from PIL import Image
    except ImportError as exc:
        return {"ok": False, "error": f"Pillow required: pip install pillow ({exc})"}

    if not image_path.is_file():
        return {"ok": False, "error": f"Image not found: {image_path}"}

    img = Image.open(image_path).convert("RGB")
    w, h = img.size
    x0, y0, x1, y1 = _schematic_crop(w, h)
    if wire_lane_xs:
        pad = max(12, int((x1 - x0) * 0.02))
        lane_x0 = max(x0, min(wire_lane_xs) - pad)
        lane_x1 = min(x1, max(wire_lane_xs) + pad)
        x0, x1 = lane_x0, lane_x1
        max_corner_pixels = max(max_corner_pixels, 40 + len(wire_lane_xs) * 12)
        max_horizontal_jogs = max(max_horizontal_jogs, 16 + len(wire_lane_xs) * 5)
    crop = img.crop((x0, y0, x1, y1))
    pixels = crop.load()
    cw, ch = crop.size

    def _is_red(r: int, g: int, b: int) -> bool:
        return r > 165 and g < 120 and b < 120 and r > g + 30

    def _is_wire(r: int, g: int, b: int) -> bool:
        """QET GUI uses red conductors; headless PNG export uses black strokes."""
        if _is_red(r, g, b):
            return True
        return r < 55 and g < 55 and b < 55

    corner_pixels = 0
    horizontal_jogs = 0
    y_lo = int(ch * 0.14)
    y_hi = int(ch * 0.90)

    for y in range(1, ch - 1):
        for x in range(1, cw - 1):
            r, g, b = pixels[x, y]
            if not _is_wire(r, g, b):
                continue
            left = _is_wire(*pixels[x - 1, y])
            right = _is_wire(*pixels[x + 1, y])
            up = _is_wire(*pixels[x, y - 1])
            down = _is_wire(*pixels[x, y + 1])
            if (left or right) and (up or down):
                corner_pixels += 1

    for y in range(y_lo, y_hi):
        x = 1
        while x < cw - 1:
            if not _is_wire(*pixels[x, y]):
                x += 1
                continue
            run_len = 1
            while x + run_len < cw - 1 and _is_wire(*pixels[x + run_len, y]):
                run_len += 1
            up = _is_wire(*pixels[x, y - 1]) if y > 0 else False
            down = _is_wire(*pixels[x, y + 1]) if y < ch - 1 else False
            if 3 <= run_len <= 40 and not up and not down:
                horizontal_jogs += 1
            x += max(run_len, 1)

    issues: List[str] = []
    if corner_pixels > max_corner_pixels:
        issues.append("wire_jog_corners")
    if horizontal_jogs > max_horizontal_jogs:
        issues.append("wire_horizontal_jogs")

    return {
        "ok": True,
        "path": str(image_path),
        "schematic_crop": [x0, y0, x1, y1],
        "corner_pixels": corner_pixels,
        "horizontal_jogs": horizontal_jogs,
        "max_corner_pixels": max_corner_pixels,
        "max_horizontal_jogs": max_horizontal_jogs,
        "issues": issues,
        "verdict": "pass" if not issues else "fail",
    }


def analyze_render_image(
    image_path: Path,
    *,
    golden_metrics: Optional[Dict[str, Any]] = None,
    bad_metrics: Optional[Dict[str, Any]] = None,
    include_wire_geometry: bool = True,
) -> Dict[str, Any]:
    """
    Heuristic visual QA for QET folio renders.

    - red_marker_clusters: unconnected terminal indicators (red dots in schematic area)
    - wire_like_pixels: dark line strokes (rough proxy for drawn conductors)

    Calibrate with golden (good) and bad_reference metrics from knowledge/golden/.
    """
    try:
        from PIL import Image
    except ImportError as exc:
        return {"ok": False, "error": f"Pillow required: pip install pillow ({exc})"}

    if not image_path.is_file():
        return {"ok": False, "error": f"Image not found: {image_path}"}

    img = Image.open(image_path).convert("RGB")
    w, h = img.size
    x0, y0, x1, y1 = _schematic_crop(w, h)
    crop = img.crop((x0, y0, x1, y1))
    pixels = crop.load()
    cw, ch = crop.size

    red_markers = 0
    wire_like = 0
    sampled = 0
    red_buckets: set[tuple[int, int]] = set()

    def _is_red(r: int, g: int, b: int) -> bool:
        return r > 165 and g < 120 and b < 120 and r > g + 30

    def _red_run_len(x: int, y: int, axis: str) -> int:
        length = 1
        if axis == "v":
            steps = [(0, -1), (0, 1)]
        else:
            steps = [(-1, 0), (1, 0)]
        for dx, dy in steps:
            nx, ny = x + dx, y + dy
            while 0 <= nx < cw and 0 <= ny < ch:
                r, g, b = pixels[nx, ny]
                if not _is_red(r, g, b):
                    break
                length += 1
                nx, ny = nx + dx, ny + dy
        return length

    def _is_red_conductor(x: int, y: int) -> bool:
        """Treat elongated red strokes as conductors, not unconnected terminal markers."""
        return _red_run_len(x, y, "v") >= 4 or _red_run_len(x, y, "h") >= 4

    red_conductor = 0
    for y in range(0, ch, 1):
        for x in range(0, cw, 1):
            sampled += 1
            r, g, b = pixels[x, y]
            if _is_red(r, g, b):
                if _is_red_conductor(x, y):
                    red_conductor += 1
                    wire_like += 1
                else:
                    red_markers += 1
                    red_buckets.add((x // 6, y // 6))
            elif r < 55 and g < 55 and b < 55:
                wire_like += 1

    red_clusters = len(red_buckets)
    red_ratio = red_markers / max(sampled, 1)
    wire_ratio = wire_like / max(sampled, 1)

    issues: List[str] = []
    if red_clusters >= 20:
        issues.append("many_red_terminal_markers")
    if wire_ratio < 0.002:
        issues.append("few_wire_strokes")

    verdict = "pass" if not issues else "fail"
    if bad_metrics and red_clusters >= int(bad_metrics.get("red_clusters", 999)):
        issues.append("matches_bad_reference_red_density")
        verdict = "fail"

    wire_geometry: Dict[str, Any] = {}
    if include_wire_geometry:
        wire_geometry = analyze_wire_geometry(image_path)
        if wire_geometry.get("ok") and wire_geometry.get("verdict") == "fail":
            issues.extend(wire_geometry.get("issues", []))
            verdict = "fail"

    delta: Dict[str, Any] = {}
    if golden_metrics:
        delta = {
            "red_clusters_delta": red_clusters - int(golden_metrics.get("red_clusters", 0)),
            "wire_ratio_delta": wire_ratio - float(golden_metrics.get("wire_ratio", 0)),
        }

    result: Dict[str, Any] = {
        "ok": True,
        "path": str(image_path),
        "size": [w, h],
        "schematic_crop": [x0, y0, x1, y1],
        "sampled_pixels": sampled,
        "red_marker_pixels": red_markers,
        "red_marker_clusters": red_clusters,
        "red_conductor_pixels": red_conductor,
        "red_ratio": round(red_ratio, 6),
        "wire_ratio": round(wire_ratio, 6),
        "issues": issues,
        "verdict": verdict,
        "golden_delta": delta,
    }
    if wire_geometry:
        result["wire_geometry"] = wire_geometry
    return result


def _schematic_crop(w: int, h: int) -> Tuple[int, int, int, int]:
    """Exclude QET chrome (project tree, title block list) for window screenshots."""
    return int(w * 0.14), int(h * 0.06), int(w * 0.99), int(h * 0.94)


def pick_folio_image(files: List[Path], *, page_index: int = 3) -> Optional[Path]:
    """Pick diagram image by index from export batch (sorted by name)."""
    images = sorted(files, key=lambda p: p.name.lower())
    if not images:
        return None
    if 0 <= page_index < len(images):
        return images[page_index]
    return images[-1]
