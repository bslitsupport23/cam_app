@echo off
REM Install script for MeetingRecorder
echo ========================================
echo MeetingRecorder Installation
echo ========================================
echo.

REM Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found in PATH
    echo Please install Python 3.9+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

echo Installing Python packages...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt --break-system-packages

if errorlevel 1 (
    echo.
    echo ERROR: Package installation failed
    echo Try running this script as Administrator
    pause
    exit /b 1
)

echo.
echo ========================================
echo Installation complete!
echo ========================================
echo.
echo Next steps:
echo 1. Run download_models.bat to download Whisper models (optional but recommended)
echo 2. Run run.bat to start the app
echo 3. For a standalone .exe, run build.bat (requires PyInstaller)
echo.
pause
