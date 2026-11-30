"""Deterministic macro layout planner for industrial electrical folios."""
from __future__ import annotations

from collections import Counter, defaultdict, deque

from qet_semantic.model import Device, ElectricalProject

from .model import (Corridor, LayoutPlan, Placement, PortLane, Rect, Zone)


SCHEMA = "qet-layout-plan/0.1"

DEVICE_SIZE = {
    "cross_reference": (26.0, 26.0),
    "terminal": (34.0, 34.0),
    "circuit_breaker": (70.0, 90.0),
    "fuse": (60.0, 80.0),
    "power_supply": (120.0, 90.0),
    "transformer": (100.0, 100.0),
    "plc_module": (260.0, 105.0),
    "relay": (70.0, 70.0),
    "contactor": (80.0, 85.0),
    "motor": (80.0, 80.0),
    "indicator": (45.0, 45.0),
    "component": (70.0, 70.0),
}


def detect_archetype(project: ElectricalProject, folio: int) -> str:
    page = next((item for item in project.folios if item.index == folio), None)
    if page is None:
        raise IndexError(f"folio {folio} is not present in semantic model")
    devices = [item for item in project.devices if item.folio == folio]
    kinds = Counter(item.kind for item in devices)
    title = page.title.lower()
    if kinds["plc_module"] or any(word in title for word in
                                  ("plc", "输入模块", "输出模块", "io模块")):
        return "plc_io"
    functional = sum(count for kind, count in kinds.items()
                     if kind != "cross_reference")
    if functional and kinds["terminal"] / functional >= 0.55:
        return "terminal"
    if (kinds["circuit_breaker"] or kinds["fuse"] or
            kinds["power_supply"] or
            any(word in title for word in ("总电", "强电", "电源"))):
        return "power"
    return "generic_layered"


def _size(device: Device) -> tuple[float, float]:
    return DEVICE_SIZE.get(device.kind, DEVICE_SIZE["component"])


def _spread(devices: list[Device], zone: Zone, columns: int,
            rationale: str) -> list[Placement]:
    if not devices:
        return []
    columns = max(1, min(columns, len(devices)))
    rows = (len(devices) + columns - 1) // columns
    x_step = zone.rect.width / columns
    y_step = zone.rect.height / max(1, rows)
    result = []
    for rank, device in enumerate(devices):
        column, row = rank % columns, rank // columns
        width, height = _size(device)
        result.append(Placement(
            device.id, zone.id,
            zone.rect.x + x_step * (column + 0.5),
            zone.rect.y + y_step * (row + 0.5),
            width, height, rank, rationale=rationale,
        ))
    return result


def _device_graph(project: ElectricalProject, folio: int) -> dict[str, set[str]]:
    port_device = {port.id: port.device_id for port in project.ports}
    devices = {device.id for device in project.devices if device.folio == folio}
    graph: dict[str, set[str]] = {identifier: set() for identifier in devices}
    for wire in project.connections:
        first = port_device.get(wire.from_port)
        second = port_device.get(wire.to_port)
        if first in devices and second in devices and first != second:
            graph[first].add(second)
            graph[second].add(first)
    return graph


def _graph_ranks(project: ElectricalProject, folio: int,
                 devices: list[Device]) -> dict[str, int]:
    graph = _device_graph(project, folio)
    roots = [item.id for item in devices
             if ("coming_arrow" in item.source_type.lower() or
                 item.role == "input")]
    if not roots:
        roots = [item.id for item in sorted(
            devices, key=lambda value: (value.position[1], value.position[0]))
                 [:1]]
    ranks: dict[str, int] = {}
    queue = deque((identifier, 0) for identifier in roots)
    while queue:
        identifier, rank = queue.popleft()
        if identifier in ranks and ranks[identifier] <= rank:
            continue
        ranks[identifier] = rank
        queue.extend((other, rank + 1) for other in graph.get(identifier, ()))
    fallback = max(ranks.values(), default=-1) + 1
    for device in devices:
        ranks.setdefault(device.id, fallback)
    return ranks


def _power(project: ElectricalProject, folio: int, page: Rect
           ) -> tuple[list[Zone], list[Placement], list[PortLane],
                      list[Corridor], list[dict]]:
    zones = [
        Zone("incoming", "incoming supply / continuation", Rect(
            page.x + 40, page.y + page.height * .62,
            page.width * .24, page.height * .28), "bottom_to_top", 10),
        Zone("protection", "isolation and protection", Rect(
            page.x + page.width * .30, page.y + page.height * .16,
            page.width * .32, page.height * .55), "bottom_to_top", 20),
        Zone("distribution", "outgoing rails / continuations", Rect(
            page.x + page.width * .66, page.y + page.height * .14,
            page.width * .29, page.height * .46), "left_to_right", 30),
        Zone("auxiliary", "indication and auxiliary loads", Rect(
            page.x + page.width * .38, page.y + page.height * .72,
            page.width * .42, page.height * .16), "left_to_right", 40),
    ]
    devices = [item for item in project.devices if item.folio == folio]
    ranks = _graph_ranks(project, folio, devices)
    incoming, protection, outgoing, auxiliary = [], [], [], []
    for device in devices:
        path = device.source_type.lower()
        if "coming_arrow" in path:
            incoming.append(device)
        elif "going_arrow" in path:
            outgoing.append(device)
        elif device.role == "protection" or device.kind in {
                "power_supply", "transformer"}:
            protection.append(device)
        elif device.role in {"signaling", "load"}:
            auxiliary.append(device)
        else:
            incoming.append(device)
    key = lambda item: (ranks[item.id], item.position[0], item.id)
    placements = (
        _spread(sorted(incoming, key=key), zones[0], 5, "supply entry order") +
        _spread(sorted(protection, key=key), zones[1], 4,
                "protection follows supply topology") +
        _spread(sorted(outgoing, key=key), zones[2], 5,
                "outgoing rails grouped together") +
        _spread(sorted(auxiliary, key=key), zones[3], 6,
                "auxiliary circuits separated from main power")
    )
    corridors = [
        Corridor("power_bus", "horizontal", Rect(
            page.x + page.width * .24, page.y + page.height * .25,
            page.width * .70, page.height * .10), "main distribution bus"),
        Corridor("power_riser", "vertical", Rect(
            page.x + page.width * .25, page.y + page.height * .18,
            page.width * .08, page.height * .67), "incoming risers"),
    ]
    constraints = [
        {"type": "ordered_zones",
         "order": ["incoming", "protection", "distribution"]},
        {"type": "separate_roles", "roles": ["protection", "signaling"]},
        {"type": "orthogonal_routing", "preferred_bends": 2},
    ]
    return zones, placements, [], corridors, constraints


def _plc(project: ElectricalProject, folio: int, page: Rect
         ) -> tuple[list[Zone], list[Placement], list[PortLane],
                    list[Corridor], list[dict]]:
    zones = [
        Zone("field", "field signal continuations", Rect(
            page.x + 35, page.y + page.height * .10,
            page.width - 70, page.height * .42), "top_to_bottom", 10),
        Zone("channels", "ordered channel wiring", Rect(
            page.x + 35, page.y + page.height * .50,
            page.width - 70, page.height * .25), "top_to_bottom", 20),
        Zone("modules", "PLC / IO modules", Rect(
            page.x + 35, page.y + page.height * .76,
            page.width - 70, page.height * .18), "left_to_right", 30),
    ]
    devices = [item for item in project.devices if item.folio == folio]
    modules = sorted((item for item in devices if item.kind == "plc_module"),
                     key=lambda item: (item.designation, item.position[0],
                                       item.id))
    refs = sorted((item for item in devices if item.kind == "cross_reference"),
                  key=lambda item: (item.designation, item.position[0],
                                    item.id))
    others = sorted((item for item in devices
                     if item.kind not in {"plc_module", "cross_reference"}),
                    key=lambda item: (item.designation, item.position[0],
                                      item.id))
    placements = (
        _spread(refs, zones[0], min(32, max(1, len(refs))),
                "field references follow channel order") +
        _spread(others, zones[1], min(24, max(1, len(others))),
                "channel devices align above module ports") +
        _spread(modules, zones[2], min(4, max(1, len(modules))),
                "PLC module parts form one horizontal bank")
    )
    module_x = {item.device_id: item.x for item in placements
                if item.zone_id == "modules"}
    channels = sorted(
        (item for item in project.plc_channels
         if item.device_id in module_x),
        key=lambda item: (
            item.direction,
            int(item.address[1:].split(".")[0]),
            int(item.address.split(".")[1]),
            item.address,
        ),
    )
    port_lanes: list[PortLane] = []
    if channels:
        step = zones[1].rect.width / len(channels)
        for order, channel in enumerate(channels):
            port_lanes.append(PortLane(
                channel.port_id, channel.device_id,
                zones[1].rect.x + step * (order + 0.5),
                zones[1].rect.y + zones[1].rect.height,
                channel.direction, order, "channel_fanout",
            ))
    corridors = [
        Corridor("channel_fanout", "vertical", zones[1].rect,
                 "one vertical lane per PLC channel"),
        Corridor("potential_bus", "horizontal", Rect(
            page.x + 35, page.y + page.height * .55,
            page.width - 70, page.height * .05),
            "shared potential distribution"),
    ]
    constraints = [
        {"type": "channel_order", "key": "numeric_address"},
        {"type": "fixed_ports", "enabled": True},
        {"type": "vertical_fanout", "crossings_allowed": False},
        {"type": "module_bank", "orientation": "horizontal"},
    ]
    return zones, placements, port_lanes, corridors, constraints


def _terminal(project: ElectricalProject, folio: int, page: Rect
              ) -> tuple[list[Zone], list[Placement], list[PortLane],
                         list[Corridor], list[dict]]:
    zones = [
        Zone("top_refs", "incoming references", Rect(
            page.x + 35, page.y + page.height * .08,
            page.width - 70, page.height * .22), "top_to_bottom", 10),
        Zone("terminal_rows", "terminal strip rows", Rect(
            page.x + 35, page.y + page.height * .34,
            page.width - 70, page.height * .44), "left_to_right", 20),
        Zone("bottom_refs", "outgoing references", Rect(
            page.x + 35, page.y + page.height * .80,
            page.width - 70, page.height * .12), "top_to_bottom", 30),
    ]
    devices = [item for item in project.devices if item.folio == folio]
    terminals = sorted((item for item in devices if item.kind == "terminal"),
                       key=lambda item: (item.designation, item.position[1],
                                         item.position[0], item.id))
    coming = sorted((item for item in devices
                     if "coming_arrow" in item.source_type.lower()),
                    key=lambda item: (item.designation, item.position[0],
                                      item.id))
    going = sorted((item for item in devices
                    if "going_arrow" in item.source_type.lower()),
                   key=lambda item: (item.designation, item.position[0],
                                     item.id))
    assigned = {item.id for item in terminals + coming + going}
    other = sorted((item for item in devices if item.id not in assigned),
                   key=lambda item: item.id)
    placements = (
        _spread(coming, zones[0], min(20, max(1, len(coming))),
                "incoming references above strip") +
        _spread(terminals + other, zones[1], 15,
                "terminals ordered in strip rows") +
        _spread(going, zones[2], min(20, max(1, len(going))),
                "outgoing references below strip")
    )
    corridors = [Corridor(
        "terminal_fanout", "vertical",
        Rect(page.x + 35, page.y + page.height * .25,
             page.width - 70, page.height * .62),
        "short vertical terminal fanout",
    )]
    constraints = [
        {"type": "terminal_pitch", "minimum": 42.0},
        {"type": "match_reference_columns", "enabled": True},
        {"type": "strip_row_capacity", "maximum": 15},
    ]
    return zones, placements, [], corridors, constraints


def _generic(project: ElectricalProject, folio: int, page: Rect
             ) -> tuple[list[Zone], list[Placement], list[PortLane],
                        list[Corridor], list[dict]]:
    zone = Zone("layered", "topology layers", Rect(
        page.x + 45, page.y + 55, page.width - 90, page.height - 110),
        "left_to_right", 10)
    devices = [item for item in project.devices if item.folio == folio]
    ranks = _graph_ranks(project, folio, devices)
    buckets: dict[int, list[Device]] = defaultdict(list)
    for device in devices:
        buckets[ranks[device.id]].append(device)
    placements: list[Placement] = []
    rank_count = max(1, len(buckets))
    for column, rank in enumerate(sorted(buckets)):
        bucket = sorted(buckets[rank],
                        key=lambda item: (item.position[1], item.id))
        sub_zone = Zone(
            f"rank_{rank}", "topology rank",
            Rect(zone.rect.x + zone.rect.width * column / rank_count,
                 zone.rect.y, zone.rect.width / rank_count,
                 zone.rect.height),
            "top_to_bottom", rank,
        )
        placements.extend(_spread(
            bucket, sub_zone, 1, f"connectivity rank {rank}"))
    corridors = [Corridor(
        "layer_routes", "horizontal", zone.rect,
        "orthogonal routes between topology ranks",
    )]
    return [zone], placements, [], corridors, [
        {"type": "topology_layering", "direction": "left_to_right"},
        {"type": "orthogonal_routing", "preferred_bends": 3},
    ]


def plan_folio(project: ElectricalProject, folio: int,
               archetype: str = "auto", width: float = 1600.0,
               height: float = 900.0) -> LayoutPlan:
    if width < 400 or height < 300:
        raise ValueError("page must be at least 400 x 300 layout units")
    selected = detect_archetype(project, folio) if archetype == "auto" \
        else archetype
    planners = {
        "power": _power,
        "plc_io": _plc,
        "terminal": _terminal,
        "generic_layered": _generic,
    }
    if selected not in planners:
        raise ValueError(f"unknown archetype {selected!r}; choose one of "
                         f"{sorted(planners)} or 'auto'")
    page = Rect(0.0, 0.0, float(width), float(height))
    zones, placements, lanes, corridors, constraints = planners[selected](
        project, folio, page)
    return LayoutPlan(
        SCHEMA, folio, selected, page, tuple(zones), tuple(placements),
        tuple(lanes), tuple(corridors), tuple(constraints),
        metadata={
            "units": "qet_scene",
            "non_mutating": True,
            "device_count": len(
                [item for item in project.devices if item.folio == folio]),
        },
    )
