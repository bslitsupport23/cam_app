@echo off
REM Build single .exe file for MeetingRecorder
echo ========================================
echo MeetingRecorder .exe Builder
echo ========================================
echo.

REM Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found
    pause
    exit /b 1
)

echo [1/5] Checking dependencies...
python -c "import cv2, numpy, PySide6, sounddevice, soundfile" 2>nul
if errorlevel 1 (
    echo ERROR: Core packages missing - run install.bat first
    pause
    exit /b 1
)
echo ✓ Dependencies OK
echo.

echo [2/5] Installing PyInstaller...
python -m pip install pyinstaller --quiet
if errorlevel 1 (
    echo ERROR: Failed to install PyInstaller
    pause
    exit /b 1
)
echo ✓ PyInstaller installed
echo.

echo [3/5] Cleaning old build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
echo ✓ Cleaned
echo.

echo [4/5] Building single .exe (this may take 5-10 minutes)...
echo Please wait...
echo.
pyinstaller --clean --noconfirm MeetingRecorder.spec

if errorlevel 1 (
    echo.
    echo ========================================
    echo ERROR: Build failed!
    echo ========================================
    echo.
    echo Check the error messages above.
    echo Common issues:
    echo   - Missing dependencies: run install.bat
    echo   - Antivirus blocking: temporarily disable
    echo   - Disk space: need ~2 GB free
    echo.
    pause
    exit /b 1
)

echo.
echo [5/5] Verifying...
if not exist "dist\MeetingRecorder.exe" (
    echo ERROR: .exe not found in dist folder
    pause
    exit /b 1
)

for %%F in ("dist\MeetingRecorder.exe") do set SIZE=%%~zF
set /a SIZE_MB=%SIZE% / 1048576
echo ✓ .exe created: %SIZE_MB% MB
echo.

echo ========================================
echo ✓ BUILD SUCCESSFUL!
echo ========================================
echo.
echo Location: dist\MeetingRecorder.exe
echo Size: ~%SIZE_MB% MB
echo.
echo IMPORTANT NOTES:
echo.
echo 1. First run will be slow (Windows Defender scans new .exe files)
echo 2. Some antivirus may flag it as suspicious (false positive)
echo 3. Whisper models need to be downloaded separately:
echo    - Run the app once
echo    - Settings tab ^> Enable Transcription
echo    - Or use download_models.bat before distributing
echo.
echo You can copy MeetingRecorder.exe to any Windows PC and run it!
echo No Python installation needed.
echo.
pause
