"""Build-server only: download the offline models that get bundled into the exe.

The app itself never downloads anything. Output (ASCII only - the Windows
build console is not UTF-8):
    models/faster-whisper-small/     speech-to-text (Hindi + English, ~460 MB)
    models/face_detection_yunet_*.onnx   face detector (~230 KB)
    models/MODELS-SHA256.txt         provenance hashes
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
WHISPER = "small"   # much better Hindi than base
# Pinning the YuNet URL at a specific commit means a branch-force push on
# opencv_zoo cannot rewrite what we ship.  Update the commit and the
# accompanying SHA-256 together whenever you refresh the detector.
YUNET_COMMIT = "6719b3ba7e3d495a38a3a9d07d7d9f1e8a46c42e"
YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/" + YUNET_COMMIT +
             "/models/face_detection_yunet/face_detection_yunet_2023mar.onnx")
# SHA-256 of the YuNet ONNX we bundle.  Verified on the build runner before
# writing the file to disk.  Empty = no pin (dev only, prints a warning).
YUNET_SHA256 = ""


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def fetch_whisper() -> bool:
    from huggingface_hub import snapshot_download
    dest = MODELS / f"faster-whisper-{WHISPER}"
    snapshot_download(repo_id=f"Systran/faster-whisper-{WHISPER}", local_dir=str(dest),
                      allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*",
                                      "preprocessor_config.json"])
    ok = (dest / "model.bin").exists()
    print(f"[whisper] {WHISPER}: {'OK' if ok else 'MISSING model.bin'}")
    return ok


def fetch_yunet() -> bool:
    dest = MODELS / "face_detection_yunet_2023mar.onnx"
    try:
        with urllib.request.urlopen(YUNET_URL, timeout=60) as r:
            data = r.read()
        if len(data) < 100_000:
            raise ValueError(f"unexpected size {len(data)} (LFS pointer?)")
        got = hashlib.sha256(data).hexdigest()
        if YUNET_SHA256:
            if got.lower() != YUNET_SHA256.lower():
                raise ValueError(f"YuNet SHA-256 does not match pin: got {got}, "
                                 f"expected {YUNET_SHA256}")
        else:
            # Dev run — print the hash so the maintainer can paste it back
            # into YUNET_SHA256 before tagging a release.
            print(f"[yunet] WARNING: no pin set; got sha256={got}")
        dest.write_bytes(data)
        # Only pass the file through the OpenCV ONNX parser AFTER the SHA-256
        # pin has been verified, so a model with a bad pin never reaches the
        # parser (where parser bugs have historically been CVE-worthy).
        import cv2
        cv2.FaceDetectorYN.create(str(dest), "", (320, 320))
        print("[yunet] OK")
        return True
    except Exception as e:
        print(f"[yunet] skipped ({e}); the app will use the OpenCV Haar/HOG detector")
        if dest.exists():
            dest.unlink()
        return False


def main() -> int:
    MODELS.mkdir(exist_ok=True)
    ok = fetch_whisper()
    fetch_yunet()
    lines = []
    for p in sorted(MODELS.rglob("*")):
        if p.is_file() and p.name != "MODELS-SHA256.txt" and ".cache" not in p.parts:
            lines.append(f"{sha256(p)}  {p.relative_to(MODELS).as_posix()}")
    (MODELS / "MODELS-SHA256.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
