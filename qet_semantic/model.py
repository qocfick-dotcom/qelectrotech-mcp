"""Tool-neutral electrical intermediate representation.

The IR deliberately contains no QET XML nodes.  QET is one adapter; layout
planners, rule engines and future CAD adapters consume the same structures.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Port:
    id: str
    device_id: str
    terminal_uuid: str
    name: str = ""
    direction: str = "passive"
    electrical_type: str = "unknown"
    position: tuple[float, float] | None = None
    orientation: str = ""


@dataclass(frozen=True)
class Device:
    id: str
    designation: str
    kind: str
    role: str
    source_type: str
    folio: int
    position: tuple[float, float]
    orientation: int = 0
    ports: tuple[str, ...] = ()
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Connection:
    id: str
    from_port: str
    to_port: str
    net_id: str
    kind: str = "wire"
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Net:
    id: str
    ports: tuple[str, ...]
    signal_type: str = "unknown"
    power_domain: str = "unknown"
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PLCChannel:
    id: str
    device_id: str
    address: str
    direction: str
    function: str = ""
    port_id: str = ""
    signal_type: str = "digital"
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Folio:
    index: int
    title: str
    device_ids: tuple[str, ...]
    connection_ids: tuple[str, ...]
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ElectricalProject:
    schema: str
    title: str
    source: dict[str, Any]
    folios: tuple[Folio, ...]
    devices: tuple[Device, ...]
    ports: tuple[Port, ...]
    plc_channels: tuple[PLCChannel, ...]
    connections: tuple[Connection, ...]
    nets: tuple[Net, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
