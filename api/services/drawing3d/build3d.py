"""Turn a Plan into a 3D scene (GLB).

Every solid thing gets the same height (the user's choice: one height for
all). Zones are flat coloured patches on the floor, cables are thin strips
just above the floor, underground paths are trenches below a see-through
ground slab. Each element is its own node named ``{kind}_{n}`` so it can be
picked and edited later.

The plan is in metres with y growing down the sheet. The GLB is Y-up with
the drawing lying on the floor: plan (x, y) -> GLB (x, height, y), centred
on the origin.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import Any

import numpy as np
import trimesh
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.validation import make_valid

from .types import (
    BUILDING, CABLE, COLUMN, CONVEYOR, MACHINE, RACK, UNDERGROUND, WALL, ZONE,
    Plan,
)

# RGBA, 0..1.
COLOURS: dict[str, tuple[float, float, float, float]] = {
    WALL: (0.80, 0.80, 0.78, 1.0),
    COLUMN: (0.55, 0.55, 0.58, 1.0),
    BUILDING: (0.70, 0.74, 0.80, 1.0),
    ZONE: (0.95, 0.80, 0.25, 0.35),
    MACHINE: (0.20, 0.45, 0.85, 1.0),
    RACK: (0.90, 0.45, 0.15, 1.0),
    CONVEYOR: (0.25, 0.70, 0.35, 1.0),
    CABLE: (0.95, 0.20, 0.20, 1.0),
    UNDERGROUND: (0.55, 0.30, 0.65, 1.0),
    "ground": (0.35, 0.37, 0.40, 0.45),
}


@dataclass
class BuildParams:
    height_m: float = 6.0
    building_wall_m: float = 0.3
    zone_thickness_m: float = 0.02
    cable_width_m: float = 0.1
    cable_height_m: float = 0.15
    underground_width_m: float = 0.6
    underground_depth_m: float = 1.0
    ground: bool = True

    @classmethod
    def from_params(cls, params: dict[str, Any] | None) -> "BuildParams":
        params = params or {}
        values = {}
        for f in fields(cls):
            if f.name in params and params[f.name] is not None:
                raw = params[f.name]
                if isinstance(f.default, bool):
                    values[f.name] = raw if isinstance(raw, bool) else str(raw).lower() in ("1", "true", "yes")
                else:
                    values[f.name] = type(f.default)(raw)
        p = cls(**values)
        if not (0.1 <= p.height_m <= 200.0):
            raise ValueError("height_m must be between 0.1 and 200")
        return p


def _material(kind: str) -> trimesh.visual.material.PBRMaterial:
    r, g, b, a = COLOURS[kind]
    return trimesh.visual.material.PBRMaterial(
        name=f"{kind}_material",
        baseColorFactor=[int(r * 255), int(g * 255), int(b * 255), int(a * 255)],
        metallicFactor=0.0,
        roughnessFactor=0.85,
        alphaMode="BLEND" if a < 1.0 else "OPAQUE",
        doubleSided=a < 1.0,
    )


def _polygons(geometry) -> list[Polygon]:
    if geometry is None or geometry.is_empty:
        return []
    if not geometry.is_valid:
        geometry = make_valid(geometry)
    if isinstance(geometry, Polygon):
        return [geometry]
    if isinstance(geometry, MultiPolygon):
        return list(geometry.geoms)
    if hasattr(geometry, "geoms"):
        out: list[Polygon] = []
        for part in geometry.geoms:
            out.extend(_polygons(part))
        return out
    return []


def _flip(points) -> list[tuple[float, float]]:
    """Plan y grows down; build space y grows up (see module docstring)."""
    return [(float(x), -float(y)) for x, y in points]


def _extrude(polygons: list[Polygon], z0: float, z1: float) -> trimesh.Trimesh | None:
    parts = []
    for polygon in polygons:
        if polygon.area < 1e-6:
            continue
        mesh = trimesh.creation.extrude_polygon(polygon, height=z1 - z0)
        mesh.apply_translation((0.0, 0.0, z0))
        parts.append(mesh)
    if not parts:
        return None
    return trimesh.util.concatenate(parts) if len(parts) > 1 else parts[0]


def element_footprint(kind: str, points, holes, p: BuildParams) -> list[Polygon]:
    if kind in (CABLE, UNDERGROUND):
        if len(points) < 2:
            return []
        width = p.cable_width_m if kind == CABLE else p.underground_width_m
        line = LineString(_flip(points))
        return _polygons(line.buffer(width / 2.0, cap_style="flat", join_style="mitre"))
    if len(points) < 3:
        return []
    shape = Polygon(_flip(points), [_flip(h) for h in holes if len(h) >= 3])
    polygons = _polygons(shape)
    if kind == BUILDING:
        shells = []
        for polygon in polygons:
            inner = polygon.buffer(-p.building_wall_m, join_style="mitre")
            shells.extend(_polygons(polygon.difference(inner)) if not inner.is_empty else [polygon])
        return shells
    return polygons


def element_z_range(kind: str, p: BuildParams) -> tuple[float, float]:
    if kind == ZONE:
        return 0.002, p.zone_thickness_m
    if kind == CABLE:
        return p.cable_height_m, p.cable_height_m + p.cable_width_m
    if kind == UNDERGROUND:
        return -p.underground_depth_m, -0.01
    return 0.0, p.height_m


def build_scene(plan: Plan, params: BuildParams | None = None) -> trimesh.Scene:
    p = params or BuildParams()
    # Centre the drawing on the origin, then rotate Z-up -> Y-up:
    # (x, y, z) -> (x, z, -y), so build (x, -y_plan, h) lands at (x, h, y_plan).
    cx, cy = plan.width_m / 2.0, -plan.depth_m / 2.0
    to_gltf = trimesh.transformations.rotation_matrix(-math.pi / 2.0, (1.0, 0.0, 0.0))
    to_gltf = to_gltf @ trimesh.transformations.translation_matrix((-cx, -cy, 0.0))

    scene = trimesh.Scene()
    materials = {kind: _material(kind) for kind in COLOURS}

    def add(mesh: trimesh.Trimesh, kind: str, name: str) -> None:
        mesh.apply_transform(to_gltf)
        mesh.visual = trimesh.visual.TextureVisuals(material=materials[kind])
        scene.add_geometry(mesh, node_name=name, geom_name=name)

    if p.ground and plan.width_m > 0 and plan.depth_m > 0:
        ground = trimesh.creation.box(extents=(plan.width_m, plan.depth_m, 0.05))
        ground.apply_translation((cx, cy, -0.025))
        add(ground, "ground", "ground")

    counters: dict[str, int] = {}
    for element in plan.elements:
        footprint = element_footprint(element.kind, element.points, element.holes, p)
        z0, z1 = element_z_range(element.kind, p)
        mesh = _extrude(footprint, z0, z1)
        if mesh is None:
            continue
        n = counters.get(element.kind, 0)
        counters[element.kind] = n + 1
        add(mesh, element.kind, f"{element.kind}_{n}")
    return scene


def export_glb(scene: trimesh.Scene, out_path: str) -> None:
    data = scene.export(file_type="glb")
    with open(out_path, "wb") as handle:
        handle.write(data)


def scene_bounds(scene: trimesh.Scene) -> np.ndarray | None:
    return None if scene.is_empty else scene.bounds
