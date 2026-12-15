# Offline sandbox first: with MODLY_OFFLINE=1 nothing below may reach the
# network (see offline_guard.py). Importing it installs the guard.
from services import offline_guard as _offline_guard  # noqa: F401

# Before any native wheel loads: use the venv's current MSVC runtime, not an
# older System32 copy (see msvc_runtime.py).
from services.msvc_runtime import preload as _preload_msvc_runtime

_preload_msvc_runtime()
