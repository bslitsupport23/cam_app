"""Find walls, columns, buildings, machines, racks, conveyors, zones, cables and
underground paths on a clean ink mask (see preprocess.py).

Everything is rule based and runs on the CPU; no model, no network. Sizes in
the rules are in metres and converted with the drawing scale, so the same
defaults work for any resolution. The result is a Plan the user can review
and correct before it becomes 3D.

Rules, in order:
1. Thick strokes (distance transform >= half the minimum wall thickness)
   are walls; small square-ish thick blobs are columns; large solid blobs
   are filled objects (classified like outlines, step 2).
2. Thin strokes that enclose an area are objects, sorted by size and shape:
   very large -> building, long and narrow -> conveyor or rack, otherwise
   machine. A machine-sized-or-larger outline that contains two or more
   other objects is a zone.
3. Thin open strokes: short aligned dashes chained together -> underground
   path; long solid lines -> cable. Small marks (text, symbols) are ignored.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import Any, Iterable

import cv2
import numpy as np

from .types import (
    BUILDING, CABLE, COLUMN, CONVEYOR, MACHINE, RACK, UNDERGROUND, WALL, ZONE,
    Element, Plan,
)


@dataclass
class DetectParams:
    wall_min_thickness_m: float = 0.15
    column_max_m: float = 1.5
    min_object_m2: float = 0.5
    building_min_m2: float = 400.0
    zone_min_m2: float = 30.0
    conveyor_max_width_m: float = 1.5
    conveyor_min_aspect: float = 5.0
    rack_max_width_m: float = 3.0
    rack_min_aspect: float = 2.5
    cable_min_length_m: float = 2.0
    dash_min_m: float = 0.15
    dash_max_m: float = 3.0
    dash_max_gap_m: float = 2.0
    min_dashes: int = 3

    @classmethod
    def from_params(cls, params: dict[str, Any] | None) -> "DetectParams":
        params = params or {}
        values = {}
        for f in fields(cls):
            if f.name in params and params[f.name] is not None:
                values[f.name] = type(f.default)(params[f.name])
        return cls(**values)


# ─── Geometry helpers ─────────────────────────────────────────────────────────

def _to_metres(contour: np.ndarray, mpp: float) -> list[tuple[float, float]]:
    return [(float(x) * mpp, float(y) * mpp) for x, y in contour.reshape(-1, 2)]


def _simplify(contour: np.ndarray, epsilon_px: float) -> np.ndarray:
    return cv2.approxPolyDP(contour, epsilon_px, True)


def _polygons_with_holes(mask: np.ndarray, epsilon_px: float) -> list[tuple[np.ndarray, list[np.ndarray]]]:
    """Outer contours of a mask with their holes (RETR_CCOMP two-level tree)."""
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None:
        return []
    tree = hierarchy[0]
    result = []
    for i, contour in enumerate(contours):
        if tree[i][3] != -1:
            continue  # a hole; collected with its parent
        outer = _simplify(contour, epsilon_px)
        if len(outer) < 3:
            continue
        holes = []
        child = tree[i][2]
        while child != -1:
            hole = _simplify(contours[child], epsilon_px)
            if len(hole) >= 3 and cv2.contourArea(hole) > 4.0:
                holes.append(hole)
            child = tree[child][0]
        result.append((outer, holes))
    return result


def _rect_dims(contour: np.ndarray) -> tuple[float, float, float]:
    """(long side, short side, angle) of the minimum-area rectangle, in px."""
    (_, _), (w, h), angle = cv2.minAreaRect(contour)
    return max(w, h), min(w, h), angle


def _centroid(contour: np.ndarray) -> tuple[float, float]:
    m = cv2.moments(contour)
    if abs(m["m00"]) < 1e-9:
        pts = contour.reshape(-1, 2).astype(float)
        return float(pts[:, 0].mean()), float(pts[:, 1].mean())
    return m["m10"] / m["m00"], m["m01"] / m["m00"]


def classify_outline(long_m: float, short_m: float, area_m2: float, p: DetectParams) -> str:
    """Kind of a closed outline from its size and shape (zones come later)."""
    if area_m2 >= p.building_min_m2:
        return BUILDING
    aspect = long_m / max(short_m, 1e-6)
    if short_m <= p.conveyor_max_width_m and aspect >= p.conveyor_min_aspect:
        return CONVEYOR
    if short_m <= p.rack_max_width_m and aspect >= p.rack_min_aspect:
        return RACK
    return MACHINE


# ─── Detection steps ──────────────────────────────────────────────────────────

def typical_stroke_px(ink: np.ndarray) -> float:
    """Median pen width over ink components.

    A stroke of width w has about 2 edge pixels per w pixels across, so
    width ~ 2 * pixels / edge pixels. Works for open lines and closed rings.
    """
    count, labels = cv2.connectedComponents(ink, connectivity=8)
    if count <= 1:
        return 1.0
    cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    edge = cv2.bitwise_and(ink, cv2.bitwise_not(cv2.erode(ink, cross)))
    area = np.bincount(labels.ravel(), minlength=count)[1:]
    edges = np.bincount(labels.ravel(), weights=(edge > 0).ravel(), minlength=count)[1:]
    keep = area >= 16
    if not keep.any():
        return 1.0
    widths = 2.0 * area[keep] / np.maximum(edges[keep], 1.0)
    return float(np.median(widths))


def split_thick(ink: np.ndarray, half_wall_px: float) -> tuple[np.ndarray, np.ndarray]:
    """(thick, thin) ink masks. Thick = strokes at least the wall thickness."""
    dist = cv2.distanceTransform(ink, cv2.DIST_L2, 5)
    core = np.where(dist >= half_wall_px, 255, 0).astype(np.uint8)
    if not core.any():
        return np.zeros_like(ink), ink.copy()
    r = max(1, int(math.ceil(half_wall_px)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    thick = cv2.bitwise_and(cv2.dilate(core, kernel), ink)
    thin = cv2.bitwise_and(ink, cv2.bitwise_not(thick))
    return thick, thin


def detect_thick(thick: np.ndarray, mpp: float, half_wall_px: float, p: DetectParams) -> list[Element]:
    elements: list[Element] = []
    count, labels, stats, _ = cv2.connectedComponentsWithStats(thick, connectivity=8)
    min_area = (2 * half_wall_px) ** 2
    wall_mask = np.zeros_like(thick)
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if area < min_area:
            continue
        component = np.where(labels[y:y + h, x:x + w] == i, 255, 0).astype(np.uint8)
        extent = area / float(w * h)
        w_m, h_m = w * mpp, h * mpp
        squareness = max(w, h) / max(1, min(w, h))
        contours, _ = cv2.findContours(component, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        outer = max(contours, key=cv2.contourArea)
        outer = outer + np.array([[x, y]])
        if max(w_m, h_m) <= p.column_max_m and extent >= 0.6 and squareness <= 2.0:
            box = cv2.boxPoints(cv2.minAreaRect(outer)).astype(np.float32)
            elements.append(Element(COLUMN, _to_metres(box, mpp), confidence=0.8, source="thick-blob"))
            continue
        if extent >= 0.85 and min(w, h) > 6 * half_wall_px:
            long_px, short_px, _ = _rect_dims(outer)
            kind = classify_outline(long_px * mpp, short_px * mpp, area * mpp * mpp, p)
            box = cv2.boxPoints(cv2.minAreaRect(outer)).astype(np.float32)
            elements.append(Element(kind, _to_metres(box, mpp), confidence=0.6, source="filled-blob"))
            continue
        wall_mask[y:y + h, x:x + w] = np.maximum(wall_mask[y:y + h, x:x + w], component)
    for outer, holes in _polygons_with_holes(wall_mask, epsilon_px=max(1.0, half_wall_px * 0.5)):
        elements.append(Element(
            WALL,
            _to_metres(outer, mpp),
            holes=[_to_metres(hole, mpp) for hole in holes],
            confidence=0.9,
            source="thick-stroke",
        ))
    return elements


def detect_outlines(thin: np.ndarray, mpp: float, p: DetectParams) -> tuple[list[Element], np.ndarray]:
    """Closed thin outlines -> objects. Also returns the labels of the strokes
    that form them, so open-path detection can skip those strokes."""
    closed = cv2.morphologyEx(thin, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, labels = cv2.connectedComponents(closed, connectivity=8)
    contours, hierarchy = cv2.findContours(closed, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    outline_labels: set[int] = set()
    found: list[tuple[str, np.ndarray, float]] = []
    if hierarchy is not None:
        tree = hierarchy[0]
        image_area = float(thin.shape[0] * thin.shape[1])
        for i, contour in enumerate(contours):
            parent = tree[i][3]
            if parent == -1:
                continue  # an outer boundary; we want the enclosed areas (holes)
            area_px = cv2.contourArea(contour)
            area_m2 = area_px * mpp * mpp
            if area_m2 < p.min_object_m2 or area_px > 0.9 * image_area:
                continue
            long_px, short_px, _ = _rect_dims(contour)
            kind = classify_outline(long_px * mpp, short_px * mpp, area_m2, p)
            polygon = _simplify(contour, max(1.0, 0.01 * cv2.arcLength(contour, True)))
            if len(polygon) < 3:
                continue
            found.append((kind, polygon, area_m2))
            px, py = contours[parent].reshape(-1, 2)[0]
            outline_labels.add(int(labels[py, px]))

    # Zones: a machine-sized-or-larger outline holding two or more objects.
    elements: list[Element] = []
    centroids = [_centroid(poly) for _, poly, _ in found]
    for index, (kind, polygon, area_m2) in enumerate(found):
        if kind == MACHINE and area_m2 >= p.zone_min_m2:
            inside = sum(
                1 for j, (cx, cy) in enumerate(centroids)
                if j != index and found[j][2] < area_m2
                and cv2.pointPolygonTest(polygon, (float(cx), float(cy)), False) > 0
            )
            if inside >= 2:
                kind = ZONE
        elements.append(Element(kind, _to_metres(polygon, mpp), confidence=0.7, source="outline"))

    open_mask = np.where(
        np.isin(labels, list(outline_labels)) if outline_labels else np.zeros_like(labels, dtype=bool),
        0, closed,
    ).astype(np.uint8)
    open_mask = cv2.bitwise_and(open_mask, thin)
    return elements, open_mask


@dataclass
class _Dash:
    center: np.ndarray
    direction: np.ndarray
    half_length: float

    def ends(self) -> tuple[np.ndarray, np.ndarray]:
        offset = self.direction * self.half_length
        return self.center - offset, self.center + offset


def _find_dashes(open_mask: np.ndarray, mpp: float, p: DetectParams) -> tuple[list[_Dash], np.ndarray]:
    """Short straight pieces that may be part of a dashed line, and the mask
    with them removed."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats(open_mask, connectivity=8)
    dashes: list[_Dash] = []
    dash_labels = []
    min_len = p.dash_min_m / mpp
    max_len = p.dash_max_m / mpp
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        ys, xs = np.nonzero(labels[y:y + h, x:x + w] == i)
        points = np.column_stack([xs + x, ys + y]).astype(np.float32)
        if len(points) < 2:
            continue
        (cx, cy), (rw, rh), angle = cv2.minAreaRect(points)
        long_px, short_px = max(rw, rh), min(rw, rh)
        if not (min_len <= long_px <= max_len):
            continue
        if long_px < 2.0 * max(short_px, 1.0):
            continue
        theta = math.radians(angle if rw >= rh else angle + 90.0)
        direction = np.array([math.cos(theta), math.sin(theta)], dtype=np.float32)
        dashes.append(_Dash(np.array([cx, cy], dtype=np.float32), direction, long_px / 2.0))
        dash_labels.append(i)
    remaining = open_mask.copy()
    if dash_labels:
        remaining[np.isin(labels, dash_labels)] = 0
    return dashes, remaining


def _chain_dashes(dashes: list[_Dash], max_gap_px: float) -> list[list[int]]:
    """Link each dash end to the nearest aligned dash end; return ordered chains."""
    links: dict[int, set[int]] = {i: set() for i in range(len(dashes))}
    for i, dash in enumerate(dashes):
        for end in dash.ends():
            best, best_d = None, max_gap_px
            for j, other in enumerate(dashes):
                if j == i:
                    continue
                if abs(float(np.dot(dash.direction, other.direction))) < 0.85:
                    continue
                for other_end in other.ends():
                    d = float(np.linalg.norm(end - other_end))
                    if d < best_d:
                        gap = other.center - dash.center
                        norm = float(np.linalg.norm(gap))
                        if norm > 0 and abs(float(np.dot(gap / norm, dash.direction))) < 0.8:
                            continue  # side by side, not end to end
                        best, best_d = j, d
            if best is not None:
                links[i].add(best)
                links[best].add(i)
    seen: set[int] = set()
    chains: list[list[int]] = []
    for start in sorted(links, key=lambda k: len(links[k])):
        if start in seen:
            continue
        # Walk from an end of the chain (a dash with one link) when possible.
        chain = [start]
        seen.add(start)
        frontier = start
        while True:
            nxt = [n for n in links[frontier] if n not in seen]
            if not nxt:
                break
            frontier = nxt[0]
            seen.add(frontier)
            chain.append(frontier)
        # Collect anything still attached (branches) so it is not lost.
        stack = [n for c in chain for n in links[c] if n not in seen]
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            chain.append(n)
            stack.extend(m for m in links[n] if m not in seen)
        chains.append(chain)
    return chains


def _chain_points(chain: list[int], dashes: list[_Dash]) -> list[tuple[float, float]]:
    first_a, first_b = dashes[chain[0]].ends()
    if len(chain) > 1:
        nxt = dashes[chain[1]].center
        start = first_a if np.linalg.norm(first_a - nxt) > np.linalg.norm(first_b - nxt) else first_b
    else:
        start = first_a
    points = [tuple(float(v) for v in start)]
    points += [tuple(float(v) for v in dashes[k].center) for k in chain]
    last_a, last_b = dashes[chain[-1]].ends()
    prev = dashes[chain[-2]].center if len(chain) > 1 else dashes[chain[-1]].center
    end = last_a if np.linalg.norm(last_a - prev) > np.linalg.norm(last_b - prev) else last_b
    points.append(tuple(float(v) for v in end))
    return points


def _segments_to_polylines(segments: list[tuple[np.ndarray, np.ndarray]], join_px: float) -> list[list[np.ndarray]]:
    remaining = list(segments)
    polylines: list[list[np.ndarray]] = []
    while remaining:
        a, b = remaining.pop(0)
        line = [a, b]
        extended = True
        while extended:
            extended = False
            for k, (c, d) in enumerate(remaining):
                for head_first in (False, True):
                    tip = line[0] if head_first else line[-1]
                    for near, far in ((c, d), (d, c)):
                        if np.linalg.norm(tip - near) <= join_px:
                            if head_first:
                                line.insert(0, far)
                            else:
                                line.append(far)
                            remaining.pop(k)
                            extended = True
                            break
                    if extended:
                        break
                if extended:
                    break
        polylines.append(line)
    return polylines


def detect_solid_lines(mask: np.ndarray, mpp: float, p: DetectParams) -> list[list[tuple[float, float]]]:
    min_len_px = max(8.0, p.cable_min_length_m / mpp)
    lines = cv2.HoughLinesP(mask, 1, math.pi / 360, threshold=max(8, int(min_len_px / 3)),
                            minLineLength=min_len_px, maxLineGap=3)
    if lines is None:
        return []
    raw = [
        (np.array([x1, y1], np.float32), np.array([x2, y2], np.float32))
        for x1, y1, x2, y2 in lines.reshape(-1, 4)
    ]
    raw.sort(key=lambda s: -float(np.linalg.norm(s[1] - s[0])))
    covered = np.zeros_like(mask)
    kept: list[tuple[np.ndarray, np.ndarray]] = []
    for a, b in raw:
        length = float(np.linalg.norm(b - a))
        samples = max(2, int(length // 2))
        ts = np.linspace(0.0, 1.0, samples)
        pts = (a[None, :] * (1 - ts[:, None]) + b[None, :] * ts[:, None]).round().astype(int)
        pts[:, 0] = pts[:, 0].clip(0, mask.shape[1] - 1)
        pts[:, 1] = pts[:, 1].clip(0, mask.shape[0] - 1)
        if covered[pts[:, 1], pts[:, 0]].mean() > 0.6 * 255:
            continue  # duplicate of a longer line on the same stroke
        kept.append((a, b))
        cv2.line(covered, tuple(int(v) for v in a), tuple(int(v) for v in b), 255, thickness=5)
    polylines = _segments_to_polylines(kept, join_px=6.0)
    return [[(float(pt[0]) * mpp, float(pt[1]) * mpp) for pt in line] for line in polylines]


def detect(ink: np.ndarray, mpp: float, params: DetectParams | None = None) -> Plan:
    if mpp <= 0:
        raise ValueError("metres per pixel must be positive")
    p = params or DetectParams()
    h, w = ink.shape[:2]
    plan = Plan(width_m=w * mpp, depth_m=h * mpp, metres_per_pixel=mpp)
    # A wall must be thick in metres AND clearly thicker than the pen used for
    # everything else, so a heavy scan line is not read as a wall.
    half_wall_px = max(1.5, (p.wall_min_thickness_m / mpp) / 2.0, 1.25 * typical_stroke_px(ink))

    thick, thin = split_thick(ink, half_wall_px)
    plan.elements.extend(detect_thick(thick, mpp, half_wall_px, p))

    outline_elements, open_mask = detect_outlines(thin, mpp, p)
    plan.elements.extend(outline_elements)

    dashes, solid = _find_dashes(open_mask, mpp, p)
    for chain in _chain_dashes(dashes, p.dash_max_gap_m / mpp):
        if len(chain) >= p.min_dashes:
            points = [(x * mpp, y * mpp) for x, y in _chain_points(chain, dashes)]
            plan.elements.append(Element(UNDERGROUND, points, confidence=0.6, source="dashed-line"))

    cables = detect_solid_lines(solid, mpp, p)
    for points in cables:
        plan.elements.append(Element(CABLE, points, confidence=0.5, source="solid-line"))
    if len(cables) > 60:
        plan.warnings.append(
            f"{len(cables)} lines were read as cables; dimension lines or hatching may be "
            "among them. Review the plan and change or delete the wrong ones."
        )
    if not plan.elements:
        plan.warnings.append("Nothing was recognised. Check the scale and that the drawing has dark lines on light paper.")
    return plan


def iter_kinds(elements: Iterable[Element], kind: str) -> Iterable[Element]:
    return (e for e in elements if e.kind == kind)
