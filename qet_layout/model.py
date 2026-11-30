"""Serializable whole-page layout plan types."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Zone:
    id: str
    purpose: str
    rect: Rect
    flow: str
    priority: int


@dataclass(frozen=True)
class Placement:
    device_id: str
    zone_id: str
    x: float
    y: float
    width: float
    height: float
    rank: int
    locked: bool = False
    rationale: str = ""


@dataclass(frozen=True)
class PortLane:
    port_id: str
    device_id: str
    x: float
    y: float
    direction: str
    order: int
    corridor_id: str


@dataclass(frozen=True)
class Corridor:
    id: str
    orientation: str
    rect: Rect
    purpose: str


@dataclass(frozen=True)
class LayoutPlan:
    schema: str
    folio: int
    archetype: str
    page: Rect
    zones: tuple[Zone, ...]
    placements: tuple[Placement, ...]
    port_lanes: tuple[PortLane, ...]
    corridors: tuple[Corridor, ...]
    constraints: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
