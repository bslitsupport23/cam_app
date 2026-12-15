"""Workflow process-node adapter (NDJSON over stdin/stdout) for drawing -> 3D."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

from .pipeline import convert

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def _emit(message: dict) -> None:
    print(json.dumps(message), flush=True)


def run_processor() -> None:
    try:
        raw = sys.stdin.readline()
        if not raw:
            raise ValueError("drawing-to-3d: missing request payload")
        data = json.loads(raw)
        input_path = (data.get("input") or {}).get("filePath")
        if not input_path or not Path(input_path).is_file():
            raise FileNotFoundError(f"drawing-to-3d: input image not found: {input_path}")
        if Path(input_path).suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError("drawing-to-3d: input must be an image (PNG, JPG, WEBP, BMP, TIFF)")
        workspace_dir = Path(
            data.get("workspaceDir")
            or os.environ.get("WORKSPACE_DIR")
            or tempfile.gettempdir()
        )
        out_dir = workspace_dir / "Drawings"
        out_path = out_dir / f"{Path(input_path).stem}_3d_{int(time.time())}.glb"
        result = convert(
            input_path,
            out_path,
            data.get("params") or {},
            progress=lambda percent, label: _emit({"type": "progress", "percent": percent, "label": label}),
        )
        counts = ", ".join(f"{k}: {v}" for k, v in result["counts"].items() if v)
        _emit({"type": "log", "message": f"Found {counts or 'nothing'}"})
        for warning in result["warnings"]:
            _emit({"type": "log", "message": f"Warning: {warning}"})
        _emit({"type": "done", "result": {"filePath": result["glb_path"]}})
    except Exception as exc:
        _emit({"type": "error", "message": f"{exc}\n{traceback.format_exc()}"})
