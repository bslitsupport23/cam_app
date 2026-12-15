"""2D factory/site drawing (scan or photo) -> 3D layout, fully offline.

POST /drawing/convert  {path, params}  reads a workspace image, writes
    <workspace>/Drawings/<name>_3d_<time>.glb plus a .plan.json next to it.
POST /drawing/rebuild  {plan, params}  builds the 3D again from a plan the
    user corrected (same JSON as the .plan.json file).
"""
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

import services.generator_registry as registry
from routers.image import _resolve_image_path, _workspace_url
from services.drawing3d import Plan, build_from_plan, convert
from services.drawing3d.build3d import BuildParams

router = APIRouter(tags=["drawing"])


class ConvertRequest(BaseModel):
    path: str
    params: dict[str, Any] = Field(default_factory=dict)


class RebuildRequest(BaseModel):
    plan: dict[str, Any]
    name: str = "drawing"
    params: dict[str, Any] = Field(default_factory=dict)


def _output_path(stem: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem)[:60] or "drawing"
    return registry.WORKSPACE_DIR / "Drawings" / f"{safe}_3d_{int(time.time() * 1000)}.glb"


def _response(result: dict[str, Any]) -> dict[str, Any]:
    response = dict(result)
    for key, url_key in (("glb_path", "url"), ("plan_path", "plan_url")):
        url = _workspace_url(Path(result[key]))
        if url:
            response[url_key] = url
    return response


@router.post("/convert")
async def convert_drawing(body: ConvertRequest):
    image = _resolve_image_path(body.path)
    try:
        result = await run_in_threadpool(convert, image, _output_path(image.stem), body.params)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _response(result)


@router.post("/rebuild")
async def rebuild_drawing(body: RebuildRequest):
    try:
        plan = Plan.from_dict(body.plan)
        params = BuildParams.from_params(body.params)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(400, f"Invalid plan: {exc}") from exc
    result = await run_in_threadpool(build_from_plan, plan, _output_path(body.name), params)
    return _response(result)
