"""Extract the electrical IR from qet_xml's lossless-enough object model."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from qet_xml.model import QetProject

from .model import (Connection, Device, ElectricalProject, Folio, Net,
                    PLCChannel, Port)


SCHEMA = "qet-electrical-ir/0.1"


def _classify(path: str) -> tuple[str, str]:
    value = path.lower()
    rules = (
        (("folio_referencing", "coming_arrow", "going_arrow"),
         ("cross_reference", "continuation")),
        (("terminal", "borne_", "bornier"), ("terminal", "interface")),
        (("circuit_breaker", "disjonct"), ("circuit_breaker", "protection")),
        (("fuse", "fusible"), ("fuse", "protection")),
        (("power_suppl", "alim."), ("power_supply", "conversion")),
        (("transformer", "transformateur"), ("transformer", "conversion")),
        (("contactor", "contacteur"), ("contactor", "switching")),
        (("relay", "relais"), ("relay", "control")),
        (("motor", "moteur"), ("motor", "load")),
        (("lamp", "lampe", "signaling"), ("indicator", "signaling")),
        (("plc", "automate", "input_output"), ("plc_module", "control")),
        (("sensor", "capteur", "detector"), ("sensor", "input")),
        (("switch", "commutateur", "bouton"), ("switch", "input")),
    )
    for needles, result in rules:
        if any(needle in value for needle in needles):
            return result
    return "component", "unknown"


def _port_type(kind: str, name: str) -> str:
    normalized = re.sub(r"\s+", "", name).upper()
    if normalized in {"PE", "PEN"}:
        return "protective_earth"
    if normalized in {"N", "N1", "N2"}:
        return "neutral"
    if re.fullmatch(r"L[123]?", normalized):
        return "ac_power"
    if normalized in {"+", "24V", "+24V", "L+"}:
        return "dc_positive"
    if normalized in {"-", "0V", "M"}:
        return "dc_return"
    if kind == "plc_module":
        return "io"
    return "passive"


class _Dsu:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def add(self, item: str) -> None:
        self.parent.setdefault(item, item)

    def find(self, item: str) -> str:
        parent = self.parent[item]
        if parent != item:
            self.parent[item] = self.find(parent)
        return self.parent[item]

    def union(self, first: str, second: str) -> None:
        self.add(first)
        self.add(second)
        a, b = self.find(first), self.find(second)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def _selected(project: QetProject, folios: Iterable[int] | None) -> list[int]:
    if folios is None:
        return list(range(len(project.diagrams)))
    result = sorted(set(int(index) for index in folios))
    for index in result:
        if index < 0 or index >= len(project.diagrams):
            raise IndexError(f"folio {index} outside 0..{len(project.diagrams)-1}")
    return result


def extract_project(project: QetProject, source_path: str = "",
                    folios: Iterable[int] | None = None) -> ElectricalProject:
    selected = _selected(project, folios)
    devices: list[Device] = []
    ports: list[Port] = []
    plc_channels: list[PLCChannel] = []
    connections_raw: list[tuple[str, str, str, dict]] = []
    folio_rows: list[tuple[int, str, list[str], list[str], dict]] = []
    port_ids: set[str] = set()
    dsu = _Dsu()

    for folio_index in selected:
        diagram = project.diagrams[folio_index]
        device_ids: list[str] = []
        connection_ids: list[str] = []
        for element in diagram.elements:
            device_id = element.uuid
            kind, role = _classify(element.definition.embed_path)
            device_port_ids: list[str] = []
            for terminal in element.definition.terminals:
                port_id = f"{device_id}:{terminal.uuid}"
                port_ids.add(port_id)
                dsu.add(port_id)
                device_port_ids.append(port_id)
                ports.append(Port(
                    id=port_id,
                    device_id=device_id,
                    terminal_uuid=terminal.uuid,
                    name=terminal.name,
                    electrical_type=_port_type(kind, terminal.name),
                    position=(element.x + terminal.x, element.y + terminal.y),
                    orientation=terminal.orientation,
                ))
                address = terminal.name.strip().upper()
                if kind == "plc_module" and re.fullmatch(
                        r"[IQ](?:\d+)\.(?:\d+)", address):
                    plc_channels.append(PLCChannel(
                        id=f"{device_id}:{address}",
                        device_id=device_id,
                        address=address,
                        direction=("input" if address.startswith("I")
                                   else "output"),
                        port_id=port_id,
                    ))
            devices.append(Device(
                id=device_id,
                designation=element.label.strip(),
                kind=kind,
                role=role,
                source_type=element.definition.embed_path,
                folio=folio_index,
                position=(element.x, element.y),
                orientation=element.orientation,
                ports=tuple(device_port_ids),
                attributes={
                    "prefix": element.prefix,
                    "link_type": element.definition.link_type,
                    "links": list(element.links),
                },
            ))
            device_ids.append(device_id)

        for number, conductor in enumerate(diagram.conductors):
            first = f"{conductor.element1}:{conductor.terminal1}"
            second = f"{conductor.element2}:{conductor.terminal2}"
            connection_id = f"f{folio_index}:c{number:04d}"
            dsu.union(first, second)
            connections_raw.append((
                connection_id, first, second,
                {"folio": folio_index, "properties": dict(conductor.props)},
            ))
            connection_ids.append(connection_id)
        folio_rows.append((
            folio_index, diagram.attrs.get("title", ""),
            device_ids, connection_ids, dict(diagram.attrs),
        ))

    groups: dict[str, list[str]] = defaultdict(list)
    for port_id in sorted(dsu.parent):
        groups[dsu.find(port_id)].append(port_id)
    connected_groups = [members for members in groups.values() if len(members) > 1]
    connected_groups.sort(key=lambda members: members[0])
    net_by_port: dict[str, str] = {}
    nets: list[Net] = []
    port_lookup = {port.id: port for port in ports}
    for number, members in enumerate(connected_groups, 1):
        net_id = f"N{number:04d}"
        types = {port_lookup[p].electrical_type for p in members
                 if p in port_lookup and
                 port_lookup[p].electrical_type not in {"passive", "unknown"}}
        signal_type = next(iter(types)) if len(types) == 1 else (
            "mixed" if types else "unknown")
        for port_id in members:
            net_by_port[port_id] = net_id
        nets.append(Net(net_id, tuple(members), signal_type=signal_type))

    connections = tuple(Connection(
        id=identifier,
        from_port=first,
        to_port=second,
        net_id=net_by_port.get(first, ""),
        attributes=attributes,
    ) for identifier, first, second, attributes in connections_raw)
    return ElectricalProject(
        schema=SCHEMA,
        title=project.title,
        source={"adapter": "qet", "path": str(Path(source_path).resolve())
                if source_path else ""},
        folios=tuple(Folio(index, title, tuple(device_ids),
                           tuple(connection_ids), attrs)
                      for index, title, device_ids, connection_ids, attrs
                      in folio_rows),
        devices=tuple(devices),
        ports=tuple(ports),
        plc_channels=tuple(plc_channels),
        connections=connections,
        nets=tuple(nets),
    )
