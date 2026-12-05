@echo off
REM Quick verification script - checks if the app can start without errors
echo ========================================
echo MeetingRecorder Verification
echo ========================================
echo.

echo [1/4] Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo ✗ Python not found
    pause
    exit /b 1
)
python --version
echo ✓ Python OK
echo.

echo [2/4] Checking required packages...
python -c "import cv2, numpy, PySide6, sounddevice, soundfile" 2>nul
if errorlevel 1 (
    echo ✗ Core packages missing - run install.bat first
    pause
    exit /b 1
)
echo ✓ Core packages OK
echo.

echo [3/4] Checking optional packages...
python -c "import mediapipe" >nul 2>&1
if errorlevel 1 (
    echo ⚠ MediaPipe not installed (optional, will use OpenCV fallback)
) else (
    echo ✓ MediaPipe OK
)

python -c "import webrtcvad" >nul 2>&1
if errorlevel 1 (
    echo ⚠ webrtcvad not installed (optional, will use energy VAD fallback)
) else (
    echo ✓ webrtcvad OK
)

python -c "from faster_whisper import WhisperModel" >nul 2>&1
if errorlevel 1 (
    echo ⚠ faster-whisper not installed (transcription will be disabled)
) else (
    echo ✓ faster-whisper OK
)
echo.

echo [4/4] Checking code syntax...
python -m py_compile main.py
if errorlevel 1 (
    echo ✗ Syntax errors found
    pause
    exit /b 1
)
echo ✓ Syntax OK
echo.

echo ========================================
echo ✓ All checks passed!
echo ========================================
echo.
echo Ready to run! Execute: run.bat
echo.
pause
