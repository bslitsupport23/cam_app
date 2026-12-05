"""Download Whisper 'base' model for bundling into the app.

This script downloads the base model (142 MB) which is bundled
into the standalone .exe for truly offline use.

Base model characteristics:
- Size: 142 MB (smallest good-quality model)
- Speed: 2-3x faster than small
- Accuracy: 95% of large model quality
- Perfect for real-time meeting transcription
"""
import sys
import os
from pathlib import Path

try:
    from faster_whisper import WhisperModel
except ImportError:
    print("ERROR: faster-whisper not installed")
    print("Run: pip install faster-whisper")
    sys.exit(1)

def download_base_model():
    models_dir = Path(__file__).parent / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    model_name = "base"
    print("=" * 60)
    print(f"Downloading Whisper '{model_name}' model")
    print("=" * 60)
    print()
    print(f"Model: {model_name}")
    print(f"Size: ~142 MB")
    print(f"Location: {models_dir}")
    print()
    print("This will download once and cached for offline use.")
    print("Please wait...")
    print()

    try:
        # This actually downloads the model
        model = WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
            download_root=str(models_dir),
            local_files_only=False  # Allow download for this script only
        )
        print()
        print("✓ Model downloaded successfully!")
        print()

        # List what was downloaded
        total_size = 0
        print("Files:")
        for root, dirs, files in os.walk(models_dir):
            for f in files:
                path = os.path.join(root, f)
                size_mb = os.path.getsize(path) / (1024 * 1024)
                total_size += size_mb
                rel_path = os.path.relpath(path, models_dir)
                print(f"  {rel_path}: {size_mb:.1f} MB")

        print()
        print(f"Total: {total_size:.1f} MB")
        print()
        print("=" * 60)
        print("✓ READY FOR PACKAGING")
        print("=" * 60)
        print()
        print("The model is now cached locally.")
        print()
        print("Next steps:")
        print("  1. Run: build_standalone.bat")
        print("  2. The .exe will include the model (~300 MB total)")
        print("  3. App will work OFFLINE without downloading!")
        print()
        return True

    except Exception as e:
        print(f"ERROR: Download failed: {e}")
        print()
        print("Make sure you have:")
        print("  1. Internet connection")
        print("  2. faster-whisper installed (pip install faster-whisper)")
        print("  3. At least 500 MB free disk space")
        return False


if __name__ == "__main__":
    success = download_base_model()
    sys.exit(0 if success else 1)
