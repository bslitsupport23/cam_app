"""Download Whisper models for offline use."""
import sys
from pathlib import Path

try:
    from faster_whisper import WhisperModel
except ImportError:
    print("ERROR: faster-whisper not installed")
    print("Run: pip install faster-whisper")
    sys.exit(1)

MODELS_DIR = Path(__file__).parent / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)

model_name = sys.argv[1] if len(sys.argv) > 1 else "small"
valid = ["tiny", "base", "small", "medium", "large-v3"]
if model_name not in valid:
    print(f"ERROR: Invalid model '{model_name}'")
    print(f"Valid models: {', '.join(valid)}")
    sys.exit(1)

print(f"Downloading {model_name} model to {MODELS_DIR}...")
print("This may take a few minutes depending on your internet speed.\n")

try:
    # Instantiating the model triggers download if not cached
    model = WhisperModel(model_name, device="cpu", compute_type="int8", download_root=str(MODELS_DIR))
    print(f"\n✓ Model '{model_name}' downloaded successfully!")
    print(f"  Location: {MODELS_DIR}")
except Exception as e:
    print(f"\n✗ Download failed: {e}")
    sys.exit(1)
