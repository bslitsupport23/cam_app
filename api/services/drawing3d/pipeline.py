"""Scan/photo of a 2D layout -> plan JSON + GLB. Fully offline, CPU only."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from .build3d import BuildParams, build_scene, export_glb
from .detect import DetectParams, detect
from .preprocess import prepare
from .types import Plan

ProgressFn = Callable[[int, str], None]


def _noop(_percent: int, _label: str) -> None:
    return None


def metres_per_pixel(sheet_width_px: int, drawing_width_m: float) -> float:
    if drawing_width_m <= 0:
        raise ValueError("drawing_width_m must be greater than 0 (real width the whole sheet shows)")
    if sheet_width_px <= 0:
        raise ValueError("drawing is empty")
    return drawing_width_m / float(sheet_width_px)


def convert(
    image_path: str | Path,
    out_glb: str | Path,
    params: dict[str, Any] | None = None,
    progress: ProgressFn = _noop,
) -> dict[str, Any]:
    """Read the drawing, detect elements, write ``out_glb`` and ``<out>.plan.json``.

    Returns a summary with the output paths, element counts and warnings.
    """
    params = dict(params or {})
    drawing_width_m = float(params.get("drawing_width_m", 100.0))
    detect_params = DetectParams.from_params(params)
    build_params = BuildParams.from_params(params)

    progress(5, "Reading drawing")
    prepared = prepare(
        Path(image_path),
        correct_perspective=bool(params.get("correct_perspective", True)),
        deskew=bool(params.get("deskew", True)),
    )
    mpp = metres_per_pixel(prepared.sheet_width_px or prepared.ink.shape[1], drawing_width_m)

    progress(30, "Finding walls, machines and paths")
    plan = detect(prepared.ink, mpp, detect_params)
    if prepared.perspective_fixed:
        plan.warnings.append("The photo was taken at an angle; it was straightened before reading.")
    if prepared.rotated_deg:
        plan.warnings.append(f"The drawing was rotated by {prepared.rotated_deg:.1f} degrees to straighten it.")

    return build_from_plan(plan, out_glb, build_params, progress)


def build_from_plan(
    plan: Plan,
    out_glb: str | Path,
    build_params: BuildParams | None = None,
    progress: ProgressFn = _noop,
) -> dict[str, Any]:
    """Write the GLB and plan JSON for an (optionally user-corrected) plan."""
    out_glb = Path(out_glb)
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    progress(70, "Building 3D")
    scene = build_scene(plan, build_params)
    export_glb(scene, str(out_glb))
    plan_path = out_glb.with_suffix(".plan.json")
    plan_path.write_text(json.dumps(plan.to_dict(), indent=1), encoding="utf-8")
    progress(100, "Done")
    return {
        "glb_path": str(out_glb),
        "plan_path": str(plan_path),
        "counts": plan.counts(),
        "warnings": list(plan.warnings),
        "width_m": plan.width_m,
        "depth_m": plan.depth_m,
    }
