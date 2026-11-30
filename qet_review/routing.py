"""Deterministic orthogonal route suggestions over a GUI scene snapshot."""
from __future__ import annotations

import copy
import heapq
from math import hypot
from typing import Any

Point = tuple[float, float]
Rect = tuple[float, float, float, float]


def _inside(point: Point, rect: Rect) -> bool:
    return (rect[0] < point[0] < rect[0] + rect[2] and
            rect[1] < point[1] < rect[1] + rect[3])


def _segment_hits_rect(a: Point, b: Point, rect: Rect) -> bool:
    if a[0] == b[0]:
        lo, hi = sorted((a[1], b[1]))
        return (rect[0] < a[0] < rect[0] + rect[2] and
                max(lo, rect[1]) < min(hi, rect[1] + rect[3]))
    if a[1] == b[1]:
        lo, hi = sorted((a[0], b[0]))
        return (rect[1] < a[1] < rect[1] + rect[3] and
                max(lo, rect[0]) < min(hi, rect[0] + rect[2]))
    return True


def _compress(points: list[Point]) -> list[Point]:
    output: list[Point] = []
    for point in points:
        if output and point == output[-1]:
            continue
        output.append(point)
        while len(output) >= 3:
            a, b, c = output[-3:]
            if ((a[0] == b[0] == c[0]) or
                    (a[1] == b[1] == c[1])):
                output.pop(-2)
            else:
                break
    return output


def points_to_segments(points: list[Point]) -> list[list[Any]]:
    segments = []
    for first, second in zip(points, points[1:]):
        dx, dy = second[0] - first[0], second[1] - first[1]
        if dx and dy:
            raise ValueError("route contains a diagonal segment")
        if dx:
            segments.append(["h", dx])
        elif dy:
            segments.append(["v", dy])
    return segments


def suggest_route(snapshot: dict[str, Any], conductor_id: str, *,
                  grid: float = 10.0, clearance: float = 5.0,
                  turn_penalty: float = 3.0) -> dict[str, Any]:
    conductor = next(
        (item for item in snapshot["conductors"]
         if item["id"] == conductor_id),
        None,
    )
    if conductor is None:
        raise KeyError(f"conductor not found: {conductor_id}")
    original = [tuple(point) for point in conductor.get("points", [])]
    if len(original) < 2:
        raise ValueError("conductor has no GUI route")

    start, end = original[0], original[-1]
    start_anchor = original[1] if len(original) > 2 else start
    end_anchor = original[-2] if len(original) > 2 else end
    excluded = {conductor.get("element1"), conductor.get("element2")}
    obstacles = []
    for element in snapshot["elements"]:
        if element["id"] in excluded:
            continue
        x, y, width, height = element["bbox"]
        obstacles.append((
            x - clearance, y - clearance,
            width + 2 * clearance, height + 2 * clearance,
        ))

    scene = snapshot.get("scene_rect")
    if scene and len(scene) == 4:
        min_x, min_y = scene[0] - 2 * grid, scene[1] - 2 * grid
        max_x = scene[0] + scene[2] + 2 * grid
        max_y = scene[1] + scene[3] + 2 * grid
    else:
        values_x = [start_anchor[0], end_anchor[0]]
        values_y = [start_anchor[1], end_anchor[1]]
        min_x, max_x = min(values_x) - 200, max(values_x) + 200
        min_y, max_y = min(values_y) - 200, max(values_y) + 200

    def key(point: Point) -> tuple[int, int]:
        return (round((point[0] - start_anchor[0]) / grid),
                round((point[1] - start_anchor[1]) / grid))

    start_key = key(start_anchor)
    end_key = key(end_anchor)

    def position(node: tuple[int, int]) -> Point:
        return (start_anchor[0] + node[0] * grid,
                start_anchor[1] + node[1] * grid)

    def blocked(point: Point) -> bool:
        return any(_inside(point, rect) for rect in obstacles)

    queue = [(0.0, 0.0, start_key, "")]
    costs = {(start_key, ""): 0.0}
    parents: dict[tuple[tuple[int, int], str],
                  tuple[tuple[int, int], str] | None] = {
                      (start_key, ""): None}
    goal_state = None
    directions = ((1, 0, "h"), (-1, 0, "h"),
                  (0, 1, "v"), (0, -1, "v"))
    while queue:
        _priority, cost, node, incoming = heapq.heappop(queue)
        state = (node, incoming)
        if cost != costs.get(state):
            continue
        if node == end_key:
            goal_state = state
            break
        current = position(node)
        for dx, dy, direction in directions:
            neighbor = (node[0] + dx, node[1] + dy)
            point = position(neighbor)
            if not (min_x <= point[0] <= max_x and
                    min_y <= point[1] <= max_y):
                continue
            if (neighbor not in (start_key, end_key) and blocked(point)):
                continue
            if any(_segment_hits_rect(current, point, rect)
                   for rect in obstacles):
                continue
            next_cost = cost + grid
            if incoming and incoming != direction:
                next_cost += turn_penalty * grid
            next_state = (neighbor, direction)
            if next_cost >= costs.get(next_state, float("inf")):
                continue
            costs[next_state] = next_cost
            parents[next_state] = state
            heuristic = (abs(neighbor[0] - end_key[0]) +
                         abs(neighbor[1] - end_key[1])) * grid
            heapq.heappush(
                queue, (next_cost + heuristic, next_cost,
                        neighbor, direction))

    if goal_state is None:
        return {
            "found": False,
            "conductor": conductor_id,
            "reason": "no orthogonal route found inside scene bounds",
        }

    nodes = []
    state = goal_state
    while state is not None:
        nodes.append(position(state[0]))
        state = parents[state]
    nodes.reverse()
    candidate = _compress([start] + nodes + [end])
    length = sum(hypot(b[0] - a[0], b[1] - a[1])
                 for a, b in zip(candidate, candidate[1:]))
    return {
        "found": True,
        "conductor": conductor_id,
        "points": [list(point) for point in candidate],
        "segments": points_to_segments(candidate),
        "bend_count": max(0, len(candidate) - 2),
        "length": length,
        "grid": grid,
        "clearance": clearance,
        "original_points": [list(point) for point in original],
        "original_bend_count": max(0, len(original) - 2),
    }


def preview_route(snapshot: dict[str, Any], suggestion: dict[str, Any],
                  review_fn) -> dict[str, Any]:
    before = review_fn(snapshot)
    candidate_snapshot = copy.deepcopy(snapshot)
    conductor = next(
        item for item in candidate_snapshot["conductors"]
        if item["id"] == suggestion["conductor"]
    )
    conductor["points"] = suggestion["points"]
    conductor["bend_count"] = suggestion["bend_count"]
    conductor["route_source"] = "candidate"
    after = review_fn(candidate_snapshot)
    target = suggestion["conductor"]
    before_keys = {
        item["key"] for item in before["findings"]
        if target in item["objects"]
    }
    after_keys = {
        item["key"] for item in after["findings"]
        if target in item["objects"]
    }
    return {
        **suggestion,
        "resolved_findings": sorted(before_keys - after_keys),
        "introduced_findings": sorted(after_keys - before_keys),
        "safe_candidate": bool(
            not (after_keys - before_keys) and
            len(after_keys) < len(before_keys)
        ),
        "before": {
            "errors": before["summary"]["errors"],
            "warnings": before["summary"]["warnings"],
            "target_findings": len(before_keys),
        },
        "after": {
            "errors": after["summary"]["errors"],
            "warnings": after["summary"]["warnings"],
            "target_findings": len(after_keys),
        },
    }
