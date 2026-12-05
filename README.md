# MeetingRecorder

**Fully offline Windows desktop app** for automatic webcam meeting recording with smart features:

- 🎥 **Auto-record**: Detects when people enter the room + start talking, records automatically
- 🔇 **Noise cancellation**: Background noise reduction + loudness normalisation
- 🎯 **Smart framing**: Digital pan/zoom keeps everyone in shot (like conference cameras)
- 📝 **Transcription**: Offline speech-to-text in Hindi & English (Whisper)
- 🔍 **Search**: Full-text search across all meeting transcripts
- 📁 **Organised library**: Meetings grouped by year/month, thumbnails, notes, tags
- ♻️ **Auto cleanup**: Compress old recordings, delete expired ones

---

## System Requirements

- **OS**: Windows 10/11 (64-bit)
- **CPU**: Intel i5 / AMD Ryzen 5 or better (for real-time processing)
- **RAM**: 8 GB minimum, 16 GB recommended
- **Storage**: 50+ GB free (meetings are video files)
- **Camera**: Any USB webcam or built-in laptop camera
- **Microphone**: Any USB/built-in mic
- **GPU** *(optional)*: NVIDIA GPU for faster transcription (otherwise uses CPU)

---

## Installation

### 1. Install Python

Download & install **Python 3.9+** from [python.org](https://www.python.org/downloads/)  
✅ Check **"Add Python to PATH"** during installation

### 2. Install Dependencies

Open a terminal in this folder and run:

```bat
install.bat
```

This installs all required packages (OpenCV, PySide6, faster-whisper, etc.)

### 3. Download Whisper Model *(optional but recommended)*

```bat
download_models.bat
```

Choose a model:
- **tiny** - fastest, least accurate (75 MB)
- **base** - fast, decent accuracy (142 MB)
- **small** - good balance, **recommended** (466 MB)
- **medium** - better quality, slower (1.5 GB)
- **large-v3** - best quality, slowest (2.9 GB)

Models are downloaded once and stored in `models/` for offline use.

---

## Usage

### Run the App

```bat
run.bat
```

Or directly:

```bat
python main.py
```

### First Launch

1. **Camera permission**: Windows may prompt for camera/mic access - allow it
2. **Settings tab**: Configure camera index, mic device, auto-record triggers
3. **Live tab**: Check the preview - you should see yourself with a green box around your face

### Auto-Recording

By default, recording starts when:
- **1+ person** detected in frame **AND**
- **Voice activity** detected (not silent)
- Sustained for **8 seconds**

Recording stops after **3 minutes** of no activity.

You can change all these in **Settings → Detection & Auto-Recording**.

### Manual Recording

If auto-record is disabled or you want manual control:
- Click **"Start Recording"** in the Live tab
- Click **"Stop Recording"** when done

### Library

All recordings appear in the **Library tab**:
- Search by transcript text, notes, or tags
- Click a meeting to see details, transcript, thumbnails
- **Star** important meetings (protected from auto-cleanup)
- Add **notes** and **tags** for organisation

### Transcription

Runs automatically in the background after each meeting. Check the Library tab - once transcription finishes, you'll see:
- Full transcript text
- Detected language (Hindi / English / auto)
- Full-text search across all transcripts

---

## Settings Overview

### Camera
- **Camera Index**: 0 = first camera, 1 = second, etc. (use Windows Camera app to check)
- **Resolution**: 1280x720 recommended (higher = better quality, more CPU/storage)
- **FPS**: 30 recommended
- **Autofocus**: Enable both hardware + software for best results
- **Low-Light Enhancement**: Boosts brightness in dark rooms

### Audio
- **Sample Rate**: 48000 Hz recommended
- **VAD Aggressiveness**: 2 = balanced (0 = sensitive, 3 = strict)
- **Noise Reduction**: Removes background hum, keyboard typing, AC noise
- **Loudness Normalisation**: Makes volume consistent across meetings

### Detection & Auto-Recording
- **Auto-Record**: Enable smart detection
- **Min People**: Minimum heads to trigger (1 = any person)
- **Require Voice**: Both people AND talking required (recommended)
- **Start After**: Delay before recording starts (avoids false alarms)
- **Stop After Idle**: Minutes of no activity before stopping
- **Pre-roll**: Seconds of video BEFORE the trigger (never miss the first words)

### Auto Framing
- **Enable**: Digital zoom follows people (like a smart conference camera)
- **Max Zoom**: How close to zoom in (2.0 = 2x)
- **Record Framed View**: Save the zoomed view (else save full frame)

### Output
- **Recordings Folder**: Where meetings are saved (default: `Videos\MeetingRecorder`)
- **Video CRF**: Lower = better quality + bigger file (23 = default)
- **Keep Raw Files**: Keep unprocessed files (debugging only)

### Transcription
- **Enable**: Turn on offline speech-to-text
- **Model**: `small` = best balance, `large-v3` = best quality
- **Language**: `auto` detects Hindi/English automatically
- **Device**: `auto` uses GPU if available, else CPU

### Cleanup
- **Compress After**: Re-encode old meetings to smaller files
- **Delete After**: Auto-delete meetings older than N days
- **Max Storage**: Delete oldest when total exceeds GB limit
- **Protect Starred**: Starred meetings never auto-deleted

### Application
- **Start Minimized**: App opens in system tray
- **Start with Windows**: Auto-launch on login (registry entry)

---

## Building a Standalone EXE

### Option 1: Standalone .exe (Recommended for distribution)

Creates a **100% portable** .exe with ZERO system dependencies:

```bat
build_standalone.bat
```

This creates `dist\MeetingRecorder.exe` (~200-300 MB) that runs on **ANY** Windows 10/11 PC:
- ✅ No Python installation needed
- ✅ No Visual C++ redistributables needed  
- ✅ No .NET framework needed
- ✅ NOTHING needs to be installed!

### Option 2: Basic .exe

```bat
build_exe.bat
```

Smaller file (~150-200 MB) but may require VC++ redistributables on some PCs.

### Testing the Build

**IMPORTANT**: Always test on a clean Windows VM (no Python, no development tools):

```bat
test_on_clean_system.bat
```

Recommended: Use **Windows Sandbox** (built into Windows 10 Pro+) for quick testing.

**Note**: The first run will be slow (Windows Defender scans new .exe files). After that it runs normally.

---

## Troubleshooting

### "Camera could not be opened"

- Check camera index in Settings (0, 1, 2, ...)
- Close other apps using the camera (Zoom, Teams, Skype, browser tabs)
- Try changing **Backend** to `msmf` or `any` in Settings
- Restart the app

### "Microphone error"

- Check Windows sound settings: **Control Panel → Sound → Recording**
- Make sure the mic is set as **Default Device**
- Restart the app

### "ffmpeg not found"

- Re-run `install.bat` - it installs `imageio-ffmpeg` which bundles ffmpeg
- Or manually download ffmpeg.exe and put it in `bin/ffmpeg.exe`

### Poor video quality / laggy

- Lower resolution in Settings (try 1280x720 or 960x540)
- Disable **Video Denoise** (CPU-intensive)
- Disable **Auto Framing** if the PC is old

### Transcription is slow

- Use a smaller model: `tiny` or `base`
- Or disable transcription entirely (you can still review videos manually)

### Storage filling up fast

- Enable **Auto Cleanup** in Settings
- Lower **Video CRF** to 28-30 (smaller files, slightly lower quality)
- Compress old meetings manually: re-run postprocessing on old sessions

---

## Folder Structure

```
MeetingRecorder/
├── app/                    # Application code
│   ├── camera.py          # Webcam capture + autofocus
│   ├── audio.py           # Mic capture + VAD
│   ├── detection.py       # Person/face detection
│   ├── framing.py         # Auto framing logic
│   ├── recorder.py        # Raw session recording
│   ├── postprocess.py     # Denoise + mux + encode
│   ├── transcribe.py      # Whisper transcription
│   ├── library.py         # SQLite database + search
│   ├── cleanup.py         # Retention policy
│   ├── session_manager.py # Auto-trigger state machine
│   └── ui/                # PySide6 GUI
├── data/                   # App data (created at runtime)
│   ├── settings.json      # User settings
│   ├── library.db         # Meeting database
│   └── logs/              # Log files
├── models/                 # Whisper models (downloaded once)
├── main.py                # App entry point
├── requirements.txt       # Python dependencies
├── install.bat            # Dependency installer
├── run.bat                # Launch script
├── build.bat              # Standalone .exe builder
├── download_models.bat    # Model downloader
└── README.md              # This file
```

Recordings are saved to your chosen folder (default: `Videos\MeetingRecorder\`), organised like:

```
Videos/MeetingRecorder/
├── 2026/
│   ├── 12-December/
│   │   ├── Meeting_2026-12-05_14-30-00/
│   │   │   ├── meeting.mp4        # Final video
│   │   │   ├── transcript.json    # Full transcript
│   │   │   ├── session.json       # Metadata
│   │   │   └── thumb_*.jpg        # Thumbnails
│   │   └── Meeting_2026-12-05_16-15-00/
│   │       └── ...
```

---

## Technical Details

### Detection Backend

- **MediaPipe** (default if installed): Fast, accurate face detection (Google's ML model)
- **OpenCV Haar + HOG** (fallback): Cascades for faces + full-body detector, always available

Detection runs at ~5 fps on downscaled frames to save CPU.

### Audio Pipeline

- **WebRTC VAD** (if installed): Industry-standard voice activity detector
- **Energy VAD** (fallback): Compares speech-band energy to noise floor
- **afftdn**: FFT-based adaptive noise filter (post-processing)
- **loudnorm**: EBU R128 loudness normalisation

### Video Encoding

- **Recording**: H.264 MKV (live-encoded via ffmpeg pipe, stays playable if the app crashes)
- **Post-processing**: Mux audio, apply filters, re-encode to MP4 with `faststart` flag
- **Compression**: Re-encode old meetings to lower CRF + smaller resolution

### Transcription

- **faster-whisper**: CTranslate2-optimised Whisper (2-4x faster than openai-whisper)
- **VAD filtering**: Skips silent segments for speed
- **Language detection**: Auto-detects Hindi/English, stores in metadata
- **Storage**: JSON with timestamped segments + full text

### Full-Text Search

- **SQLite FTS5**: Virtual table indexes transcript + notes + tags
- **Match syntax**: `"exact phrase"`, `term1 OR term2`, `term1 -excluded`

### Auto Framing

- Computes bounding box around all detected heads
- Smooth exponential easing + dead-zone to avoid jitter
- Keeps faces on the upper-third line (cinematic framing)
- Limits zoom to avoid pixelation

---

## Privacy & Security

✅ **100% offline** - no cloud, no internet, no telemetry  
✅ All data stored locally on your PC  
✅ You control retention (auto-delete, manual delete, or keep forever)  
✅ No account, no login, no tracking

---

## Credits

Built with:
- [OpenCV](https://opencv.org/) - Computer vision
- [PySide6](https://doc.qt.io/qtforpython/) - GUI framework
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) - Offline speech-to-text
- [ffmpeg](https://ffmpeg.org/) - Video/audio processing
- [MediaPipe](https://google.github.io/mediapipe/) - Face detection
- [WebRTC VAD](https://github.com/wiseman/py-webrtcvad) - Voice activity detection

---

## License

This project is provided as-is for personal use. Feel free to modify and extend as needed.

---

## Support

For issues or questions, check the [GitHub Issues](https://github.com/yourusername/MeetingRecorder/issues) or modify the code directly (it's yours now!)

---

**Enjoy automatic, intelligent meeting recording - completely offline! 🎥✨**
