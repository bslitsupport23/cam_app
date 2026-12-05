@echo off
REM Build 100%% standalone .exe - ZERO system dependencies
echo ========================================
echo MeetingRecorder STANDALONE Builder
echo ========================================
echo.
echo Building a truly portable .exe that runs on ANY Windows 10/11 PC
echo No Python, no VC++ redist, NOTHING needs to be installed!
echo.

REM Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found on BUILD machine
    echo (End users won't need Python, but YOU need it to build)
    pause
    exit /b 1
)

echo [1/6] Installing required packages...
python -m pip install --upgrade pip wheel setuptools --quiet
python -m pip install pyinstaller --quiet
if errorlevel 1 (
    echo ERROR: Failed to install PyInstaller
    pause
    exit /b 1
)
echo ✓ PyInstaller ready
echo.

echo [2/6] Verifying dependencies...
python -c "import cv2, numpy, PySide6, sounddevice, soundfile, imageio_ffmpeg" 2>nul
if errorlevel 1 (
    echo ERROR: Core packages missing
    echo Run install.bat first!
    pause
    exit /b 1
)
echo ✓ Core packages OK
echo.

echo [3/6] Checking for Whisper model...
if exist "models\*" (
    echo ✓ Models found - will be bundled into .exe
) else (
    echo ⚠ No models found in models/ folder
    echo   The app will work but transcription will be disabled
    echo.
    echo   To include transcription in the .exe:
    echo   1. Run: download_base_model.py
    echo   2. Then run build_standalone.bat again
    echo.
)
pause
echo.

echo [4/6] Cleaning old build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist __pycache__ rmdir /s /q __pycache__
for /d /r %%d in (__pycache__) do @if exist "%%d" rmdir /s /q "%%d"
echo ✓ Cleaned
echo.

echo [4/6] Building standalone .exe...
echo.
echo This will take 5-15 minutes depending on your PC.
echo The build process:
echo   - Collects all Python libraries
echo   - Bundles all DLLs (including VC++ runtime)
echo   - Embeds ffmpeg binary
echo   - Compresses with UPX
echo   - Creates single ~200-300 MB file
echo.
echo Please be patient...
echo.

pyinstaller --clean --noconfirm MeetingRecorder_Standalone.spec

if errorlevel 1 (
    echo.
    echo ========================================
    echo ERROR: Build failed!
    echo ========================================
    echo.
    pause
    exit /b 1
)

echo.
echo [5/6] Verifying build...
if not exist "dist\MeetingRecorder.exe" (
    echo ERROR: .exe not created
    pause
    exit /b 1
)

for %%F in ("dist\MeetingRecorder.exe") do set SIZE=%%~zF
set /a SIZE_MB=%SIZE% / 1048576
echo ✓ Executable created: %SIZE_MB% MB
echo.

echo [6/6] Creating README for distribution...
(
echo MeetingRecorder - Portable Edition
echo ====================================
echo.
echo 100%% STANDALONE - NO INSTALLATION NEEDED!
echo.
echo FEATURES:
echo   - Auto-record meetings when people enter + talk
echo   - Smart camera framing
echo   - Noise cancellation
echo   - Offline transcription ^(Hindi + English^)
echo   - Full-text search library
echo.
echo HOW TO USE:
echo   1. Copy MeetingRecorder.exe anywhere
echo   2. Double-click to run
echo   3. Grant camera/microphone permissions
echo   4. Done!
echo.
echo FIRST RUN:
echo   - Windows may show "Windows protected your PC"
echo     Click "More info" then "Run anyway"
echo   - First launch is slow ^(Windows scans new .exe files^)
echo   - After first run, starts instantly
echo.
echo SYSTEM REQUIREMENTS:
echo   - Windows 10/11 ^(64-bit^)
echo   - 4 GB RAM minimum, 8 GB recommended
echo   - Webcam + Microphone
echo   - 100 MB free disk space for app
echo   - Additional space for recordings
echo.
echo NO INTERNET REQUIRED!
echo 100%% offline after first setup.
echo.
echo RECORDINGS LOCATION:
echo   Default: C:\Users\^<YourName^>\Videos\MeetingRecorder\
echo   Change in Settings tab
echo.
echo TRANSCRIPTION:
echo   First time you enable transcription, the app will
echo   download the AI model ^(~500 MB^). This is one-time.
echo   After that, everything works offline.
echo.
echo TROUBLESHOOTING:
echo   - "Windows protected your PC" = Click "More info" ^> "Run anyway"
echo   - Antivirus warning = Safe to allow ^(false positive^)
echo   - Camera not working = Check Windows privacy settings
echo   - Slow first run = Normal ^(Windows Defender scan^)
echo.
echo PRIVACY:
echo   All data stays on YOUR computer.
echo   No cloud, no internet, no tracking.
echo.
) > "dist\README.txt"

echo ✓ README created
echo.

echo ========================================
echo ✓✓✓ BUILD SUCCESSFUL! ✓✓✓
echo ========================================
echo.
echo Location: dist\MeetingRecorder.exe
echo Size: %SIZE_MB% MB
echo.
echo WHAT'S INCLUDED:
echo   ✓ Python runtime
echo   ✓ All libraries ^(OpenCV, PySide6, etc.^)
echo   ✓ VC++ runtime DLLs
echo   ✓ ffmpeg binary
echo   ✓ Everything needed to run!
echo.
echo ZERO DEPENDENCIES:
echo   This .exe runs on ANY Windows 10/11 PC
echo   No Python, no Visual C++, NOTHING needs to be installed!
echo.
echo DISTRIBUTION:
echo   Copy "dist\MeetingRecorder.exe" and "dist\README.txt"
echo   to any PC and run!
echo.
echo NEXT STEPS:
echo   1. Test on THIS PC: Run dist\MeetingRecorder.exe
echo   2. Test on a CLEAN VM ^(no Python installed^)
echo   3. If it works, distribute!
echo.
pause
