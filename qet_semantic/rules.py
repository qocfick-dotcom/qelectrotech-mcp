"""Conservative semantic/ERC checks over the tool-neutral IR."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from .model import ElectricalProject


@dataclass(frozen=True)
class SemanticFinding:
    rule: str
    severity: str
    message: str
    objects: tuple[str, ...] = ()
    folio: int | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["key"] = "|".join(
            (self.rule, "" if self.folio is None else str(self.folio),
             ",".join(sorted(self.objects))))
        return result


def review_project(project: ElectricalProject) -> dict[str, Any]:
    findings: list[SemanticFinding] = []
    ports = {port.id: port for port in project.ports}
    connected = Counter()
    for connection in project.connections:
        missing = tuple(port_id for port_id in
                        (connection.from_port, connection.to_port)
                        if port_id not in ports)
        if missing:
            findings.append(SemanticFinding(
                "S001", "error", "导线引用了不存在的元件端子",
                (connection.id, *missing),
                connection.attributes.get("folio"),
            ))
            continue
        connected[connection.from_port] += 1
        connected[connection.to_port] += 1
        if connection.from_port == connection.to_port:
            findings.append(SemanticFinding(
                "S002", "error", "导线两端连接到同一个端子",
                (connection.id, connection.from_port),
                connection.attributes.get("folio"),
            ))

    # QET terminal symbols often store strip/terminal numbering in dynamic
    # text fields that qet_xml intentionally does not interpret yet.  Treating
    # every blank terminal label as a missing device designation is noisy and
    # would make the rule gate unusable.
    exempt = {"cross_reference", "terminal"}
    for device in project.devices:
        if device.kind not in exempt and not device.designation:
            findings.append(SemanticFinding(
                "S010", "warning", "功能元件缺少设备代号",
                (device.id,), device.folio,
                {"kind": device.kind, "source_type": device.source_type},
            ))
        if (device.kind not in exempt and device.ports and
                not any(connected[port_id] for port_id in device.ports)):
            findings.append(SemanticFinding(
                "S011", "warning", "功能元件所有端子均未连接",
                (device.id,), device.folio,
                {"designation": device.designation, "kind": device.kind},
            ))

    for net in project.nets:
        if net.signal_type == "mixed":
            findings.append(SemanticFinding(
                "S020", "warning", "同一网络含有冲突的电气端口类型",
                (net.id,), evidence={"ports": list(net.ports)},
            ))

    rows = [finding.to_dict() for finding in findings]
    errors = sum(row["severity"] == "error" for row in rows)
    warnings = sum(row["severity"] == "warning" for row in rows)
    return {
        "schema": project.schema,
        "summary": {
            "passed": errors == 0,
            "errors": errors,
            "warnings": warnings,
            "findings": len(rows),
        },
        "findings": rows,
    }
