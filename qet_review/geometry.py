"""Geometry snapshots and deterministic review for QET projects.

This module deliberately reports *measured facts*.  It does not attempt to
judge electrical intent or visual style. GUI snapshots contain final
QGraphicsScene geometry; qet_xml remains an explicitly marked fallback.
"""
from __future__ import annotations

from math import hypot
from typing import Any

from qet_xml.model import Diagram

from .model import Finding

Rect = tuple[float, float, float, float]
Point = tuple[float, float]


def _definition_rect(element) -> Rect:
    dom = element.definition.dom
    width = float(dom.get("width", "40") or 40)
    height = float(dom.get("height", "40") or 40)
    hotspot_x = float(dom.get("hotspot_x", "0") or 0)
    hotspot_y = float(dom.get("hotspot_y", "0") or 0)
    if element.orientation % 2:
        width, height = height, width
        hotspot_x, hotspot_y = hotspot_y, hotspot_x
    return (
        element.x - hotspot_x,
        element.y - hotspot_y,
        max(width, 1.0),
        max(height, 1.0),
    )


def _terminal_point(element, terminal_uuid: str) -> Point:
    terminal = next(
        (item for item in element.definition.terminals
         if item.uuid == terminal_uuid),
        None,
    )
    if terminal is None:
        return (element.x, element.y)
    x, y = terminal.x, terminal.y
    orientation = element.orientation % 4
    if orientation == 1:
        x, y = -y, x
    elif orientation == 2:
        x, y = -x, -y
    elif orientation == 3:
        x, y = y, -x
    return (element.x + x, element.y + y)


def _route_points(start: Point, end: Point, path) -> list[Point]:
    if path:
        points = [start]
        x, y = start
        for orientation, length in path:
            if orientation == "h":
                x += float(length)
            else:
                y += float(length)
            points.append((x, y))
        if hypot(points[-1][0] - end[0], points[-1][1] - end[1]) > 1.0:
            points.append(end)
        return points
    if start[0] == end[0] or start[1] == end[1]:
        return [start, end]
    # QET's exact autoroute is GUI-side.  A single orthogonal elbow is a
    # deterministic approximation suitable for early collision feedback.
    return [start, (start[0], end[1]), end]


def _rect_intersection(a: Rect, b: Rect) -> Rect | None:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2 = min(a[0] + a[2], b[0] + b[2])
    y2 = min(a[1] + a[3], b[1] + b[3])
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2 - x1, y2 - y1)


def _point_in_rect(point: Point, rect: Rect, clearance: float = 0.0) -> bool:
    return (
        rect[0] - clearance < point[0] < rect[0] + rect[2] + clearance
        and rect[1] - clearance < point[1] < rect[1] + rect[3] + clearance
    )


def _segment_hits_rect(a: Point, b: Point, rect: Rect) -> bool:
    if a[0] == b[0]:
        x = a[0]
        lo, hi = sorted((a[1], b[1]))
        return rect[0] < x < rect[0] + rect[2] and \
            max(lo, rect[1]) < min(hi, rect[1] + rect[3])
    if a[1] == b[1]:
        y = a[1]
        lo, hi = sorted((a[0], b[0]))
        return rect[1] < y < rect[1] + rect[3] and \
            max(lo, rect[0]) < min(hi, rect[0] + rect[2])
    return False


def _point_in_polygon(point: Point, polygon: list[Point]) -> bool:
    inside = False
    x, y = point
    previous = polygon[-1]
    for current in polygon:
        x1, y1 = previous
        x2, y2 = current
        if ((y1 > y) != (y2 > y)):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
        previous = current
    return inside


def _orientation(a: Point, b: Point, c: Point) -> float:
    return ((b[0] - a[0]) * (c[1] - a[1]) -
            (b[1] - a[1]) * (c[0] - a[0]))


def _segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    first = _orientation(a, b, c)
    second = _orientation(a, b, d)
    third = _orientation(c, d, a)
    fourth = _orientation(c, d, b)
    return first * second < 0 and third * fourth < 0


def _segment_hits_polygon(a: Point, b: Point,
                          polygon: list[Point]) -> bool:
    if _point_in_polygon(a, polygon) or _point_in_polygon(b, polygon):
        return True
    return any(
        _segments_intersect(a, b, c, d)
        for c, d in zip(polygon, polygon[1:] + polygon[:1])
    )


def _segment_hits_element(a: Point, b: Point,
                          element: dict[str, Any]) -> bool:
    polygons = element.get("shape_polygons", [])
    if polygons:
        return any(
            _segment_hits_polygon(a, b, [tuple(point) for point in polygon])
            for polygon in polygons
        )
    return _segment_hits_rect(a, b, tuple(element["bbox"]))


def _segment_shape_contact(a: Point, b: Point,
                           element: dict[str, Any],
                           step: float = 0.5) -> tuple[float, float]:
    """Return approximate occupied length and first-to-last contact span."""
    ink_rects = [
        tuple(rect) for rect in element.get("ink_rects", [])
        if len(rect) == 4
    ]
    polygons = [
        [tuple(point) for point in polygon]
        for polygon in element.get("shape_polygons", [])
    ] if not ink_rects else []
    length = hypot(b[0] - a[0], b[1] - a[1])
    if not ink_rects and not polygons:
        return ((length, length)
                if _segment_hits_rect(a, b, tuple(element["bbox"]))
                else (0.0, 0.0))
    if length == 0:
        return (0.0, 0.0)
    samples = max(1, int(length / step))
    hits = []
    for index in range(samples + 1):
        distance = length * index / samples
        ratio = distance / length
        point = (
            a[0] + (b[0] - a[0]) * ratio,
            a[1] + (b[1] - a[1]) * ratio,
        )
        if (any(_point_in_rect(point, rect) for rect in ink_rects) or
                any(_point_in_polygon(point, polygon)
                    for polygon in polygons)):
            hits.append(distance)
    if not hits:
        return (0.0, 0.0)
    occupied = min(length, len(hits) * length / samples)
    return (occupied, hits[-1] - hits[0])


def _orthogonal_intersection(a: Point, b: Point,
                             c: Point, d: Point) -> Point | None:
    """Return an interior orthogonal segment intersection, if any."""
    first_vertical = a[0] == b[0]
    second_vertical = c[0] == d[0]
    if first_vertical == second_vertical:
        return None
    if first_vertical:
        vertical_a, vertical_b, horizontal_a, horizontal_b = a, b, c, d
    else:
        vertical_a, vertical_b, horizontal_a, horizontal_b = c, d, a, b
    point = (vertical_a[0], horizontal_a[1])
    vx1, vx2 = sorted((vertical_a[1], vertical_b[1]))
    hx1, hx2 = sorted((horizontal_a[0], horizontal_b[0]))
    if vx1 < point[1] < vx2 and hx1 < point[0] < hx2:
        return point
    return None


def _same_point(a: Point, b: Point, tolerance: float = 0.5) -> bool:
    return hypot(a[0] - b[0], a[1] - b[1]) <= tolerance


def snapshot_folio(diagram: Diagram, folio: int = 0) -> dict[str, Any]:
    elements_by_uuid = {element.uuid: element for element in diagram.elements}
    elements = []
    for element in diagram.elements:
        rect = _definition_rect(element)
        elements.append({
            "id": element.uuid,
            "label": element.label,
            "symbol": element.definition.embed_path,
            "position": [element.x, element.y],
            "orientation": element.orientation,
            "bbox": list(rect),
            "terminals": [
                {
                    "id": terminal.uuid,
                    "name": terminal.name,
                    "position": list(_terminal_point(element, terminal.uuid)),
                }
                for terminal in element.definition.terminals
            ],
        })

    conductors = []
    for index, conductor in enumerate(diagram.conductors):
        first = elements_by_uuid.get(conductor.element1)
        second = elements_by_uuid.get(conductor.element2)
        if first is None or second is None:
            points: list[Point] = []
        else:
            points = _route_points(
                _terminal_point(first, conductor.terminal1),
                _terminal_point(second, conductor.terminal2),
                conductor.path,
            )
        conductors.append({
            "id": f"conductor:{index}",
            "element1": conductor.element1,
            "terminal1": conductor.terminal1,
            "element2": conductor.element2,
            "terminal2": conductor.terminal2,
            "num": conductor.props.get("num", ""),
            "points": [list(point) for point in points],
            "bend_count": max(0, len(points) - 2),
            "route_source": "explicit" if conductor.path else "xml_estimate",
        })

    return {
        "source": "qet_xml_estimate",
        "folio": folio,
        "title": diagram.attrs.get("title", ""),
        "elements": elements,
        "conductors": conductors,
        "limitations": [
            "text bounding boxes are not available without QET GUI scene RPC",
            "autorouted conductor points are estimated",
        ],
    }


def review_snapshot(snapshot: dict[str, Any], *,
                    clearance: float = 5.0,
                    max_bends: int = 4) -> dict[str, Any]:
    """Review either exact GUI geometry or the XML-derived fallback."""
    folio = int(snapshot.get("folio", 0))
    findings: list[Finding] = []
    elements = snapshot["elements"]

    for index, first in enumerate(elements):
        for second in elements[index + 1:]:
            overlap = _rect_intersection(tuple(first["bbox"]),
                                         tuple(second["bbox"]))
            if overlap:
                findings.append(Finding(
                    rule="G001",
                    severity="error",
                    message="Element bounding boxes overlap.",
                    folio=folio,
                    objects=[first["id"], second["id"]],
                    region=list(overlap),
                    measurement={"overlap_area": overlap[2] * overlap[3]},
                    suggestions=[{
                        "operation": "move_element",
                        "object": second["id"],
                        "constraint": f"keep at least {clearance}px clearance",
                    }],
                ))

    elements_by_id = {element["id"]: element for element in elements}
    boxes = {element_id: tuple(element["bbox"])
             for element_id, element in elements_by_id.items()}
    for conductor in snapshot["conductors"]:
        points = [tuple(point) for point in conductor["points"]]
        if not points:
            findings.append(Finding(
                rule="G004",
                severity="error",
                message="Conductor references a missing element or terminal.",
                folio=folio,
                objects=[conductor["id"]],
            ))
            continue
        if conductor["bend_count"] > max_bends:
            findings.append(Finding(
                rule="G007",
                severity="warning",
                message="Conductor has more bends than the configured limit.",
                folio=folio,
                objects=[conductor["id"]],
                measurement={
                    "bend_count": conductor["bend_count"],
                    "maximum": max_bends,
                },
                suggestions=[{
                    "operation": "reroute_conductor",
                    "object": conductor["id"],
                    "goal": "reduce_bends",
                }],
            ))
        excluded = {
            item for item in
            (conductor.get("element1"), conductor.get("element2")) if item
        }
        for element_id, rect in boxes.items():
            if element_id in excluded:
                continue
            contacts = [
                _segment_shape_contact(
                    a, b, elements_by_id[element_id])
                for a, b in zip(points, points[1:])
                if _segment_hits_rect(a, b, rect)
            ]
            contacts = [item for item in contacts if item[0] > 0]
            if contacts:
                occupied_length = sum(item[0] for item in contacts)
                contact_span = max(item[1] for item in contacts)
                exact = conductor["route_source"] != "xml_estimate"
                body_crossing = contact_span >= 5.0
                findings.append(Finding(
                    rule="G004",
                    severity=("error" if exact and body_crossing
                              else "warning"),
                    message=(
                        "Conductor route passes through another element."
                        if exact and body_crossing
                        else "Conductor route touches another element."
                        if exact
                        else "Estimated autoroute may pass through another "
                             "element; confirm with the QET GUI scene."
                    ),
                    folio=folio,
                    confidence=("high"
                                if exact
                                else "low"),
                    evidence=conductor["route_source"],
                    objects=[conductor["id"], element_id],
                    region=list(rect),
                    measurement={
                        "occupied_length": round(occupied_length, 2),
                        "contact_span": round(contact_span, 2),
                        "body_crossing_threshold": 5.0,
                    },
                    suggestions=[{
                        "operation": "reroute_conductor",
                        "object": conductor["id"],
                        "avoid": element_id,
                    }],
                ))

    texts = [
        text
        for element in elements
        for text in element.get("texts", [])
        if len(text.get("bbox", [])) == 4 and text.get("text", "").strip()
    ]
    for text in texts:
        text_rect = tuple(text["bbox"])
        parent = text.get("parent_element")
        for element_id, rect in boxes.items():
            if element_id == parent:
                continue
            overlap = _rect_intersection(text_rect, rect)
            if overlap:
                text_area = max(text_rect[2] * text_rect[3], 1.0)
                overlap_ratio = overlap[2] * overlap[3] / text_area
                # Small intersections are common for tightly packed terminal
                # labels and symbol connection zones. Report only substantial
                # occlusion so the agent is not flooded with layout noise.
                if overlap_ratio < 0.6:
                    continue
                findings.append(Finding(
                    rule="G002",
                    severity="warning",
                    message="Element text overlaps another element.",
                    folio=folio,
                    confidence="high",
                    evidence=snapshot["source"],
                    objects=[text["id"], element_id],
                    region=list(overlap),
                    measurement={
                        "overlap_area": overlap[2] * overlap[3],
                        "text_overlap_ratio": round(overlap_ratio, 3),
                    },
                    suggestions=[{
                        "operation": "move_text",
                        "object": text["id"],
                        "avoid": element_id,
                        "clearance": clearance,
                    }],
                ))

    conductors = snapshot["conductors"]
    for index, first in enumerate(conductors):
        first_points = [tuple(point) for point in first.get("points", [])]
        for second in conductors[index + 1:]:
            first_elements = {
                item for item in
                (first.get("element1"), first.get("element2")) if item
            }
            second_elements = {
                item for item in
                (second.get("element1"), second.get("element2")) if item
            }
            if first_elements & second_elements:
                continue
            second_points = [tuple(point)
                             for point in second.get("points", [])]
            crossing = next((
                point
                for a, b in zip(first_points, first_points[1:])
                for c, d in zip(second_points, second_points[1:])
                if (point := _orthogonal_intersection(a, b, c, d))
            ), None)
            if crossing is None:
                continue
            known_junctions = [
                tuple(point)
                for point in first.get("junctions", []) +
                second.get("junctions", [])
            ]
            if any(_same_point(crossing, point)
                   for point in known_junctions):
                continue
            exact = (
                first.get("route_source") != "xml_estimate" and
                second.get("route_source") != "xml_estimate"
            )
            findings.append(Finding(
                rule="G005",
                severity="warning",
                message="Two unrelated conductors cross without a junction.",
                folio=folio,
                confidence="high" if exact else "low",
                evidence="gui_scene" if exact else "xml_estimate",
                objects=[first["id"], second["id"]],
                region=[crossing[0] - 2, crossing[1] - 2, 4, 4],
                measurement={"x": crossing[0], "y": crossing[1]},
                suggestions=[{
                    "operation": "reroute_conductor",
                    "object": second["id"],
                    "avoid": first["id"],
                    "at": list(crossing),
                }],
            ))

    error_count = sum(item.severity == "error" for item in findings)
    warning_count = sum(item.severity == "warning" for item in findings)
    repair_batches: dict[tuple[str, str], dict[str, Any]] = {}
    for finding in findings:
        if not finding.suggestions:
            continue
        suggestion = finding.suggestions[0]
        operation = suggestion.get("operation", "")
        target = suggestion.get("object", "")
        if not operation or not target:
            continue
        batch = repair_batches.setdefault((operation, target), {
            "operation": operation,
            "object": target,
            "rules": [],
            "avoid": [],
            "finding_keys": [],
            "maximum_severity": "warning",
        })
        if finding.rule not in batch["rules"]:
            batch["rules"].append(finding.rule)
        avoid = suggestion.get("avoid")
        if avoid and avoid not in batch["avoid"]:
            batch["avoid"].append(avoid)
        batch["finding_keys"].append(finding.key)
        if finding.severity == "error":
            batch["maximum_severity"] = "error"

    return {
        "source": snapshot["source"],
        "scene_sync": snapshot.get(
            "scene_sync",
            "disk_fallback" if snapshot["source"] == "qet_xml_estimate"
            else "unknown",
        ),
        "document_revision": snapshot.get("document_revision", ""),
        "folio": folio,
        "summary": {
            "passed": error_count == 0,
            "errors": error_count,
            "warnings": warning_count,
            "findings": len(findings),
        },
        "findings": [item.to_dict() for item in findings],
        "repair_batches": list(repair_batches.values()),
        "metrics": {
            "element_count": len(elements),
            "conductor_count": len(snapshot["conductors"]),
            "exact_routes": sum(
                item["route_source"] != "xml_estimate"
                for item in snapshot["conductors"]
            ),
        },
        "limitations": snapshot.get("limitations", []),
    }


def review_folio(diagram: Diagram, folio: int = 0,
                 *, clearance: float = 5.0,
                 max_bends: int = 4) -> dict[str, Any]:
    return review_snapshot(
        snapshot_folio(diagram, folio),
        clearance=clearance,
        max_bends=max_bends,
    )
