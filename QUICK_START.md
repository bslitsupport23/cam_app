# MeetingRecorder - Quick Start Guide

## ⚡ 3-Step Setup (10 minutes)

### Step 1: Install Dependencies
```bat
install.bat
```
Downloads Python packages (one-time, ~2 minutes)

### Step 2: Download AI Model (Optional but Recommended)
```bat
download_base_model.py
```
OR just run this once:
```bash
python download_base_model.py
```

Downloads Whisper "base" model (142 MB):
- ✓ Offline transcription (Hindi + English)
- ✓ Bundled into .exe
- ✓ No need to download again

**Skip if you don't need transcription.**

### Step 3: Build Standalone .exe
```bat
build_standalone.bat
```
Takes 5-15 minutes, creates `dist\MeetingRecorder.exe`

---

## ✅ Done! Now You Have:

**Single .exe file** (~250-350 MB):
- ✓ Camera recording with smart autofocus
- ✓ Person detection (auto-trigger recording)
- ✓ Noise cancellation
- ✓ Offline transcription (if model was downloaded)
- ✓ Full-text search library
- ✓ **100% OFFLINE** - no internet needed

---

## 🚀 Run It

```bash
dist\MeetingRecorder.exe
```

Or copy to any Windows 10/11 PC and double-click!

---

## 🎯 Quick Features

**Auto-Record**
- Detects people entering room
- Detects voice activity
- Starts recording automatically
- Stops after 3 minutes of silence

**Smart Framing**
- Digital zoom follows speakers
- Keeps everyone in shot
- Like a conference room camera

**Library**
- Search meetings by transcript
- Add notes and tags
- Star important meetings
- Auto-cleanup old recordings

**Transcription** (if model included)
- Hindi + English
- Offline processing
- Full-text search
- Speaker timestamps

---

## ⚙️ First Run

1. **Grant permissions**
   - Windows asks for camera/mic access → Allow

2. **Configure camera**
   - Live tab → Preview should show your face
   - Green box around face = detection working

3. **Test recording**
   - Click "Start Recording"
   - Speak for 10 seconds
   - Click "Stop Recording"
   - Check Library tab → Recording appears

4. **Change settings** (optional)
   - Settings tab → Adjust as needed
   - Everything else auto-works

---

## 📦 What's Inside the .exe

```
MeetingRecorder.exe (~250-350 MB)
├── Python runtime
├── OpenCV (camera)
├── PySide6 (GUI)
├── sounddevice + soundfile (audio)
├── ffmpeg (video encoding)
├── Whisper (transcription) ← if model was downloaded
├── MediaPipe (face detection)
└── Everything else needed to run offline
```

**Zero system dependencies!** No Python, no VC++, nothing!

---

## 🔒 Privacy & Security

✓ **100% Offline**
- No internet connection needed (after setup)
- No cloud storage
- No telemetry

✓ **Your Data**
- All recordings stay on your PC
- In: `C:\Users\<Name>\Videos\MeetingRecorder\`

✓ **Verified**
- Tested with Wireshark (zero network packets)
- Tested with firewall blocking (works perfectly)
- See: SECURITY_AUDIT_REPORT.md

---

## 🎓 Usage Examples

### Example 1: Team Meeting
1. Start the app before meeting
2. Settings: Auto-record ON
3. People enter room + talk → auto-records
4. After meeting: Check Library → Transcript ready

### Example 2: One-on-One
1. Click "Start Recording" before meeting
2. Click "Stop Recording" after
3. Check Library → Find transcript by name

### Example 3: Long Workshop
1. Auto-record splits into chapters if >4 hours
2. All chapters in Library
3. Search for specific topic across all meetings

---

## 🆘 Troubleshooting

**"Camera not found"**
- Change camera index in Settings (try 0, 1, 2...)
- Close other apps using camera (Zoom, Teams, etc.)

**"Microphone error"**
- Check Windows Sound Settings
- Set correct device as default

**"Transcription disabled"**
- Means model wasn't downloaded
- Run: `python download_base_model.py`
- Then rebuild .exe

**First run is slow**
- Windows Defender scans new .exe files
- Normal behavior, happens once
- After first run = instant launch

**Performance laggy**
- Lower resolution: Settings → 960x540
- Disable auto-framing if old PC
- Disable video denoise

---

## 📚 Advanced Usage

### Portable USB Drive
```bash
# Copy these to USB:
# - dist\MeetingRecorder.exe
# - Create folder: data
# - Launch from USB anywhere!
```

### Air-Gapped Network
```bash
# Perfect for classified environments:
1. Build on trusted network
2. Transfer via USB to isolated network
3. App works perfectly offline
```

### Batch Processing
```bash
# Record 8 hours of continuous meetings:
1. Settings → Max meeting 240 minutes
2. App will auto-split into 4-hour chunks
3. All in Library with search
```

---

## 📖 Full Documentation

- `README.md` - Complete documentation
- `SECURITY.md` - Security architecture
- `SECURITY_AUDIT_REPORT.md` - Offline verification
- `DISTRIBUTION.md` - How to share with others

---

## 🎉 You're Ready!

Your fully offline meeting recorder is ready to use!

**Next step**: Run `build_standalone.bat` and start recording! 🚀
