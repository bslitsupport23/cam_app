"""Offline 2D factory/site drawing -> 3D layout (GLB).

No AI model and no network: OpenCV reads the scan, rules sort what it finds
(walls, columns, buildings, zones, machines, racks, conveyors, cables,
underground paths), trimesh builds the 3D scene.
"""
from .pipeline import build_from_plan, convert
from .types import ELEMENT_CLASSES, Element, Plan

__all__ = ["ELEMENT_CLASSES", "Element", "Plan", "build_from_plan", "convert"]
