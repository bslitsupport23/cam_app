# Distribution Guide

## Building a Single .exe File

### Quick Start

```bat
build_exe.bat
```

This creates `dist\MeetingRecorder.exe` (~150-250 MB single file)

---

## Build Options

### Option 1: Basic .exe (Recommended)

**What**: Single executable, models downloaded on first run  
**Size**: ~150-200 MB  
**Best for**: Sharing with tech-savvy users

```bat
build_exe.bat
```

Result: `dist\MeetingRecorder.exe`

### Option 2: Portable Package

**What**: Folder with .exe + pre-downloaded models  
**Size**: ~600 MB - 3 GB (depending on model)  
**Best for**: Offline distribution, USB drives

```bat
REM First download models
download_models.bat

REM Then build
build_exe.bat

REM Then create portable package
build_portable.bat
```

Result: `MeetingRecorder_Portable.zip`

---

## Distribution Checklist

### For Basic .exe

- [ ] Run `build_exe.bat`
- [ ] Test on a clean Windows 10/11 VM (no Python installed)
- [ ] Check first-run experience (Windows Defender scan)
- [ ] Include README with:
  - System requirements
  - First run = slow (Defender scan)
  - Transcription requires model download

### For Portable Package

- [ ] Download desired Whisper model (`small` recommended)
- [ ] Build .exe
- [ ] Run `build_portable.bat`
- [ ] Test the portable folder on another PC
- [ ] ZIP includes:
  - `MeetingRecorder.exe`
  - `models\` (with downloaded models)
  - `README.txt`

---

## Common Issues

### "Windows protected your PC" warning

**Cause**: Unsigned executable  
**Solution**: Click "More info" → "Run anyway"  
**For distribution**: Consider code signing certificate

### Antivirus false positive

**Cause**: PyInstaller executables are sometimes flagged  
**Solutions**:
- Submit to antivirus vendors (VirusTotal)
- Use `--debug=all` to see what triggers detection
- Consider alternative packagers (Nuitka, cx_Freeze)

### Large file size

**Normal**: 150-250 MB is expected for bundled Python + OpenCV + PySide6  
**Reduce**:
- Remove unused packages in requirements.txt before building
- Use `--exclude-module` in .spec file
- UPX compression (enabled by default)

### Models not loading

**Cause**: Models folder not included in bundle  
**Solution**:
- Build includes empty `models\` folder
- User downloads models on first run OR
- Pre-package models using `build_portable.bat`

---

## Customization

### Add an Icon

1. Get a `.ico` file (256x256 recommended)
2. Edit `MeetingRecorder.spec`:
   ```python
   icon='path/to/icon.ico'
   ```
3. Rebuild

### Change App Name

Edit `MeetingRecorder.spec`:
```python
name='YourAppName'
```

### Reduce Size

Edit `MeetingRecorder.spec` excludes section:
```python
excludes=[
    'matplotlib',
    'scipy',
    'pandas',
    # Add more unused packages
]
```

---

## Testing Strategy

### Test Environment

Always test on a **clean Windows VM** with:
- No Python installed
- No Visual C++ redistributables
- Fresh user profile

### Test Checklist

- [ ] App launches without console window
- [ ] Camera permissions prompt appears
- [ ] Settings can be changed and saved
- [ ] Manual recording works
- [ ] Auto-recording triggers correctly
- [ ] Recorded meeting appears in Library
- [ ] Video playback works (via system player)
- [ ] Transcription works (after model download)
- [ ] App survives system restart

---

## Deployment

### Local Network

Share via:
- Network drive
- Intranet web server
- USB drive

### Internet

Options:
- GitHub Releases
- Google Drive / Dropbox
- Self-hosted server

**Include**:
- README.md
- System requirements
- Known issues
- Support contact

---

## Updating

When distributing updates:

1. Version numbering: Edit `app/__init__.py`
   ```python
   __version__ = "1.1.0"
   ```

2. Changelog: Document what changed

3. Auto-update: Not included (add if needed)
   - Check version on startup
   - Download new .exe
   - Replace and restart

---

## Legal

If distributing:
- Include licenses for bundled libraries (OpenCV, Qt, etc.)
- Add your own license
- Consider privacy policy (even though fully offline)
- Mention webcam/mic usage in README

---

## Support

Common user questions:

**Q: Why is the .exe so large?**  
A: Includes Python + all libraries for offline use

**Q: Is it safe?**  
A: 100% offline, no telemetry. Some antivirus flag Python bundled apps

**Q: Do I need to install anything?**  
A: No, just run the .exe

**Q: Where are recordings saved?**  
A: Default: `C:\Users\<Name>\Videos\MeetingRecorder\`

**Q: Can I move the .exe?**  
A: Yes, copy anywhere. Data folder created next to .exe or in AppData
