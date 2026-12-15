"""Turn a scan or photo of a drawing into a clean, upright ink mask.

Steps: load (unicode-safe), shrink very large images, flatten uneven lighting
(phone photos), optional perspective fix (photo of a sheet taken at an angle),
binarise (ink = 255), drop specks, straighten a slightly rotated scan.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass
class Prepared:
    ink: np.ndarray          # uint8, 255 where there is ink
    scale: float             # resized pixels per original pixel
    rotated_deg: float       # deskew rotation that was applied
    perspective_fixed: bool
    sheet_width_px: int = 0  # sheet width before deskew padding; scale is set against it


def load_color(path: Path) -> np.ndarray:
    # cv2.imread cannot open non-ASCII paths on Windows; decode the bytes instead.
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Not a readable image: {path.name}")
    return image


def _resize(image: np.ndarray, max_side: int) -> tuple[np.ndarray, float]:
    h, w = image.shape[:2]
    side = max(h, w)
    if side <= max_side:
        return image, 1.0
    scale = max_side / side
    resized = cv2.resize(image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    return resized, scale


def _flatten_lighting(gray: np.ndarray) -> np.ndarray:
    """Divide by a smooth background estimate: shadows and paper tint go away.

    The estimate is a wide median on a 1/8-size copy, so filled shapes up to a
    sixth of the sheet are not mistaken for background. Evenly lit scans are
    returned unchanged.
    """
    h, w = gray.shape[:2]
    small = cv2.resize(gray, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
    k = max(3, (min(small.shape[:2]) // 6) | 1)
    background_small = cv2.medianBlur(small, k)
    if float(np.percentile(background_small, 5)) >= 200.0:
        return gray
    background = cv2.resize(background_small, (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.divide(gray, np.maximum(background, 1), scale=255)


def _order_quad(points: np.ndarray) -> np.ndarray:
    pts = points.reshape(4, 2).astype(np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype=np.float32)


def fix_perspective(gray: np.ndarray) -> tuple[np.ndarray, bool]:
    """Warp a photographed sheet flat, if a sheet outline is clearly visible."""
    h, w = gray.shape[:2]
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    best_area = 0.0
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < 0.35 * w * h:
            continue
        approx = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
        if len(approx) == 4 and cv2.isContourConvex(approx) and area > best_area:
            best, best_area = approx, area
    if best is None:
        return gray, False
    quad = _order_quad(best)
    # Already (almost) the whole image and axis-aligned: nothing to fix.
    corners = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    if np.max(np.abs(quad - corners)) < 0.03 * max(w, h):
        return gray, False
    # A sheet photographed on a desk: outside the quad is clearly darker than
    # the paper. A drawing whose outer wall is a big rectangle has white paper
    # on both sides and must not be cropped to that wall.
    inside = np.zeros_like(gray)
    cv2.fillConvexPoly(inside, quad.astype(np.int32), 255)
    outside_pixels = gray[inside == 0]
    inside_pixels = gray[inside > 0]
    if outside_pixels.size == 0 or float(np.mean(outside_pixels)) > 0.75 * float(np.median(inside_pixels)):
        return gray, False
    top = np.linalg.norm(quad[1] - quad[0])
    bottom = np.linalg.norm(quad[2] - quad[3])
    left = np.linalg.norm(quad[3] - quad[0])
    right = np.linalg.norm(quad[2] - quad[1])
    out_w = max(int(round(max(top, bottom))), 2)
    out_h = max(int(round(max(left, right))), 2)
    target = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(quad, target)
    warped = cv2.warpPerspective(gray, matrix, (out_w, out_h), flags=cv2.INTER_LINEAR, borderValue=255)
    # Trim the sheet edge itself so it is not read as a wall.
    margin = max(2, int(0.01 * min(out_w, out_h)))
    return warped[margin:-margin, margin:-margin].copy(), True


def binarize(gray: np.ndarray) -> np.ndarray:
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    return ink


def remove_specks(ink: np.ndarray, min_area_px: int) -> np.ndarray:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if count <= 1:
        return ink
    keep = np.zeros(count, dtype=bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_area_px
    return np.where(keep[labels], 255, 0).astype(np.uint8)


def estimate_skew_deg(ink: np.ndarray) -> float:
    """Median deviation of long straight lines from the nearest axis."""
    h, w = ink.shape[:2]
    min_len = max(20, min(h, w) // 8)
    lines = cv2.HoughLinesP(ink, 1, math.pi / 720, threshold=80, minLineLength=min_len, maxLineGap=4)
    if lines is None:
        return 0.0
    deviations = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
        dev = ((angle + 45.0) % 90.0) - 45.0
        deviations.append(dev)
    if len(deviations) < 3:
        return 0.0
    return float(np.median(deviations))


def rotate(ink: np.ndarray, angle_deg: float) -> np.ndarray:
    h, w = ink.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle_deg, 1.0)
    cos, sin = abs(matrix[0, 0]), abs(matrix[0, 1])
    new_w = int(h * sin + w * cos)
    new_h = int(h * cos + w * sin)
    matrix[0, 2] += new_w / 2 - w / 2
    matrix[1, 2] += new_h / 2 - h / 2
    rotated = cv2.warpAffine(ink, matrix, (new_w, new_h), flags=cv2.INTER_NEAREST, borderValue=0)
    return rotated


def prepare(
    path: Path,
    *,
    max_side: int = 3000,
    correct_perspective: bool = True,
    deskew: bool = True,
    min_speck_px: int = 6,
) -> Prepared:
    color = load_color(path)
    color, scale = _resize(color, max_side)
    gray = cv2.cvtColor(color, cv2.COLOR_BGR2GRAY)
    perspective_fixed = False
    if correct_perspective:
        gray, perspective_fixed = fix_perspective(gray)
    gray = _flatten_lighting(gray)
    ink = binarize(gray)
    ink = remove_specks(ink, min_speck_px)
    sheet_width_px = int(ink.shape[1])
    rotated = 0.0
    if deskew:
        skew = estimate_skew_deg(ink)
        if 0.3 <= abs(skew) <= 10.0:
            ink = rotate(ink, skew)
            rotated = skew
    return Prepared(
        ink=ink,
        scale=scale,
        rotated_deg=rotated,
        perspective_fixed=perspective_fixed,
        sheet_width_px=sheet_width_px,
    )
