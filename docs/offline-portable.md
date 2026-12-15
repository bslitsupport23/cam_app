# Offline portable build and Drawing → 3D

## Portable, sandboxed app

The Windows build is a zip (`Modly-Portable-<version>-win-x64.zip`). To use it, unzip it anywhere (a local folder or a USB drive) and run `Modly.exe`. Nothing needs to be installed on the PC: no Node and no Python. Python and every package come inside the zip (`resources/python-embed`).

**Files stay in one folder.** Everything the app writes goes to `ModlyData\` next to `Modly.exe`:

- settings
- workspace
- models
- logs
- temp files
- caches
- the "home" folder its Python sees

Nothing goes to `%APPDATA%`, `%TEMP%` or your profile (`electron/main/sandbox.ts`).

**The app works offline.** Nothing may leave the machine:

- **Pages and Electron requests:** a request filter cancels anything that is not loopback or a local file, and a dead proxy catches the rest.
- **Node in the main process:** sockets to anything other than loopback are refused.
- **Python:** `services/offline_guard.py` is also installed as the bundled Python's `sitecustomize.py`, so it covers extension venvs too. It refuses DNS lookups and connections other than loopback. `HF_HUB_OFFLINE`, `PIP_NO_INDEX` and a dead `HTTPS_PROXY` are set as well.
- **No updates or browser:** the update check is off, and links never open a browser.

As a result, model downloads and installing extensions from GitHub do not work in this build. Only what ships in the zip, or what you copy in by hand, is available.

For a hard guarantee on top of this, also block `Modly.exe` and `resources\python-embed\python.exe` in Windows Firewall (outbound).

## Drawing → 3D layout

Workflow node **Drawing to 3D Layout** (`src/areas/workflows/nodes/drawing-to-3d`), or `POST /drawing/convert {path, params}`.

Input is a scan or photo (PNG/JPG) of a factory or site plan. Output is a GLB, plus a `.plan.json` next to it listing everything that was found.

It runs on the CPU with OpenCV rules and needs no AI model (`api/services/drawing3d`):

| On the drawing | Becomes |
|---|---|
| Thick strokes | Walls (extruded, rooms stay open) |
| Small solid squares | Columns |
| Large closed outline (≥ 400 m²) | Building shell (walls only, no roof) |
| Closed outline holding 2+ objects | Zone (flat coloured floor patch) |
| Long narrow outline (≤ 1.5 m wide) | Conveyor |
| Narrow outline (≤ 3 m wide) | Rack |
| Other closed outlines | Machine |
| Dashed lines | Underground path (trench below a see-through floor) |
| Long solid open lines | Cable |

Set **Drawing Width (m)**: the real width that the whole image shows. All sizes are worked out from it. One **Height** is used for everything that stands up.

Photos taken at an angle are straightened, small rotations are corrected, and uneven lighting is evened out.

To correct mistakes, edit the `.plan.json` and send it to `POST /drawing/rebuild {plan, params}`. Each 3D node is named `{kind}_{n}` (`machine_0`, `cable_3`, …).

Text and dimension labels are not read: there is no OCR yet. Lines from dimensions or hatching can come out as cables, and the plan's `warnings` says so.
