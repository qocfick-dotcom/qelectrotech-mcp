"""Stable, machine-actionable review result types."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    message: str
    folio: int
    confidence: str = "high"
    evidence: str = "deterministic"
    objects: list[str] = field(default_factory=list)
    region: list[float] = field(default_factory=list)
    measurement: dict[str, Any] = field(default_factory=dict)
    suggestions: list[dict[str, Any]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return "|".join([
            self.rule,
            str(self.folio),
            ",".join(sorted(self.objects)),
        ])

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["key"] = self.key
        return out
