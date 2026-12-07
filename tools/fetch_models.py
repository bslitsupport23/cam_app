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
YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
             "face_detection_yunet_2023mar.onnx")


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
        dest.write_bytes(data)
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
