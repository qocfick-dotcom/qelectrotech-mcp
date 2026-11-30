"""Dependency-free SVG rendering of a non-mutating layout plan."""
from __future__ import annotations

from html import escape

from .model import LayoutPlan


ZONE_COLORS = {
    "incoming": "#E8F3FF",
    "protection": "#FFF3D6",
    "distribution": "#E9F8EE",
    "auxiliary": "#F4EAFE",
    "field": "#E8F3FF",
    "channels": "#F7F8FA",
    "modules": "#E9F8EE",
    "terminal_rows": "#FFF3D6",
    "top_refs": "#E8F3FF",
    "bottom_refs": "#E9F8EE",
    "layered": "#F7F8FA",
}


def render_svg(plan: LayoutPlan) -> str:
    width, height = plan.page.width, plan.page.height
    rows = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {width:g} {height:g}" '
        f'width="{width:g}" height="{height:g}">',
        '<rect width="100%" height="100%" fill="#FFFFFF"/>',
        '<style>text{font-family:Segoe UI,Arial,sans-serif}'
        '.zone{stroke:#8A98A8;stroke-width:1.5;stroke-dasharray:8 5}'
        '.device{fill:#FFFFFF;stroke:#263746;stroke-width:2}'
        '.label{font-size:12px;fill:#1F2933;text-anchor:middle}'
        '.zlabel{font-size:15px;font-weight:600;fill:#52606D}'
        '.lane{stroke:#E25555;stroke-width:1;opacity:.65}'
        '.corridor{fill:#4C78A8;opacity:.09;stroke:#4C78A8;'
        'stroke-width:1}</style>',
        f'<text x="24" y="30" font-size="18" font-weight="700">'
        f'Folio {plan.folio} - {escape(plan.archetype)}</text>',
    ]
    for corridor in plan.corridors:
        r = corridor.rect
        rows.append(
            f'<rect class="corridor" x="{r.x:g}" y="{r.y:g}" '
            f'width="{r.width:g}" height="{r.height:g}">'
            f'<title>{escape(corridor.purpose)}</title></rect>')
    for zone in plan.zones:
        r = zone.rect
        fill = ZONE_COLORS.get(zone.id, "#F7F8FA")
        rows.append(
            f'<rect class="zone" x="{r.x:g}" y="{r.y:g}" '
            f'width="{r.width:g}" height="{r.height:g}" fill="{fill}"/>')
        rows.append(
            f'<text class="zlabel" x="{r.x + 8:g}" y="{r.y + 20:g}">'
            f'{escape(zone.id)} - {escape(zone.purpose)}</text>')
    for lane in plan.port_lanes:
        rows.append(
            f'<line class="lane" x1="{lane.x:g}" y1="70" '
            f'x2="{lane.x:g}" y2="{lane.y:g}">'
            f'<title>{escape(lane.port_id)}</title></line>')
    for placement in plan.placements:
        left = placement.x - placement.width / 2
        top = placement.y - placement.height / 2
        rows.append(
            f'<rect class="device" x="{left:g}" y="{top:g}" '
            f'width="{placement.width:g}" height="{placement.height:g}" '
            f'rx="4"><title>{escape(placement.device_id)} - '
            f'{escape(placement.rationale)}</title></rect>')
        short_id = placement.device_id.strip("{}")[:10]
        rows.append(
            f'<text class="label" x="{placement.x:g}" '
            f'y="{placement.y + 4:g}">{escape(short_id)}</text>')
    rows.append("</svg>")
    return "".join(rows)
