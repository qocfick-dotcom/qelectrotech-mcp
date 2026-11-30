"""Deterministic validation of macro layout plans."""
from __future__ import annotations

from .model import LayoutPlan


def _bbox(item):
    return (
        item.x - item.width / 2, item.y - item.height / 2,
        item.x + item.width / 2, item.y + item.height / 2,
    )


def review_plan(plan: LayoutPlan) -> dict:
    findings = []
    page = plan.page
    placed = {item.device_id for item in plan.placements}
    expected = int(plan.metadata.get("device_count", 0))
    if len(placed) != expected:
        findings.append({
            "rule": "L001", "severity": "error",
            "message": "not every semantic device has one placement",
            "measurement": {"expected": expected, "placed": len(placed)},
        })
    for placement in plan.placements:
        left, top, right, bottom = _bbox(placement)
        if (left < page.x or top < page.y or
                right > page.x + page.width or
                bottom > page.y + page.height):
            findings.append({
                "rule": "L002", "severity": "error",
                "message": "device placement extends outside page",
                "objects": [placement.device_id],
                "region": [left, top, right, bottom],
            })
    for index, first in enumerate(plan.placements):
        a = _bbox(first)
        for second in plan.placements[index + 1:]:
            b = _bbox(second)
            overlap_x = min(a[2], b[2]) - max(a[0], b[0])
            overlap_y = min(a[3], b[3]) - max(a[1], b[1])
            if overlap_x > 1 and overlap_y > 1:
                findings.append({
                    "rule": "L003", "severity": "error",
                    "message": "planned device rectangles overlap",
                    "objects": [first.device_id, second.device_id],
                    "measurement": {
                        "overlap_width": overlap_x,
                        "overlap_height": overlap_y,
                    },
                })
    lane_x = [item.x for item in plan.port_lanes]
    if len(lane_x) != len(set(lane_x)):
        findings.append({
            "rule": "L010", "severity": "error",
            "message": "PLC channel lanes are not unique",
        })
    errors = sum(item["severity"] == "error" for item in findings)
    warnings = sum(item["severity"] == "warning" for item in findings)
    return {
        "schema": plan.schema,
        "folio": plan.folio,
        "archetype": plan.archetype,
        "summary": {
            "passed": errors == 0,
            "errors": errors,
            "warnings": warnings,
            "findings": len(findings),
        },
        "findings": findings,
    }
