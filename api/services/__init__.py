# Before any native wheel loads: use the venv's current MSVC runtime, not an
# older System32 copy (see msvc_runtime.py).
from services.msvc_runtime import preload as _preload_msvc_runtime

_preload_msvc_runtime()
