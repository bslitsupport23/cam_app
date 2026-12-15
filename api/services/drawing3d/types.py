"""Data types shared by the drawing-to-3D pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Element classes, in drawing order (later ones are drawn on top in 3D).
WALL = "wall"
COLUMN = "column"
BUILDING = "building"
ZONE = "zone"
MACHINE = "machine"
RACK = "rack"
CONVEYOR = "conveyor"
CABLE = "cable"
UNDERGROUND = "underground"

ELEMENT_CLASSES = (WALL, COLUMN, BUILDING, ZONE, MACHINE, RACK, CONVEYOR, CABLE, UNDERGROUND)

# Classes stored as a closed outline (polygon) vs. an open path (polyline).
AREA_CLASSES = frozenset({WALL, COLUMN, BUILDING, ZONE, MACHINE, RACK, CONVEYOR})
PATH_CLASSES = frozenset({CABLE, UNDERGROUND})


@dataclass
class Element:
    """One thing found on the drawing, in metres on the drawing plane.

    ``points`` is the outer outline for area classes and the path for path
    classes. ``holes`` only applies to area classes (e.g. a wall ring around a
    room). x grows to the right and y grows down the sheet, like the image.
    """

    kind: str
    points: list[tuple[float, float]]
    holes: list[list[tuple[float, float]]] = field(default_factory=list)
    confidence: float = 1.0
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "points": [[round(x, 4), round(y, 4)] for x, y in self.points],
            "holes": [[[round(x, 4), round(y, 4)] for x, y in hole] for hole in self.holes],
            "confidence": round(self.confidence, 3),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Element":
        kind = str(data.get("kind", ""))
        if kind not in ELEMENT_CLASSES:
            raise ValueError(f"Unknown element kind: {kind!r}")
        points = [(float(x), float(y)) for x, y in data.get("points", [])]
        holes = [[(float(x), float(y)) for x, y in hole] for hole in data.get("holes", [])]
        return cls(
            kind=kind,
            points=points,
            holes=holes,
            confidence=float(data.get("confidence", 1.0)),
            source=str(data.get("source", "")),
        )


@dataclass
class Plan:
    """Everything detected on one drawing, ready to be turned into 3D."""

    width_m: float
    depth_m: float
    metres_per_pixel: float
    elements: list[Element] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        counts = {kind: 0 for kind in ELEMENT_CLASSES}
        for element in self.elements:
            counts[element.kind] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "width_m": round(self.width_m, 4),
            "depth_m": round(self.depth_m, 4),
            "metres_per_pixel": self.metres_per_pixel,
            "counts": self.counts(),
            "warnings": list(self.warnings),
            "elements": [element.to_dict() for element in self.elements],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Plan":
        return cls(
            width_m=float(data["width_m"]),
            depth_m=float(data["depth_m"]),
            metres_per_pixel=float(data.get("metres_per_pixel", 0.0)),
            elements=[Element.from_dict(item) for item in data.get("elements", [])],
            warnings=[str(w) for w in data.get("warnings", [])],
        )
