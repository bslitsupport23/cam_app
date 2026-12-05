@echo off
REM Create portable package (folder with .exe + pre-downloaded models)
echo ========================================
echo Portable Package Builder
echo ========================================
echo.

if not exist "dist\MeetingRecorder.exe" (
    echo ERROR: .exe not found
    echo Run build_exe.bat first!
    pause
    exit /b 1
)

echo Creating portable package...
echo.

REM Create package folder
set PKG=MeetingRecorder_Portable
if exist %PKG% rmdir /s /q %PKG%
mkdir %PKG%
mkdir "%PKG%\models"

REM Copy exe
echo [1/4] Copying executable...
copy "dist\MeetingRecorder.exe" "%PKG%\" >nul
echo ✓ Executable copied

REM Copy models if they exist
echo [2/4] Checking for models...
if exist "models\*" (
    xcopy "models\*" "%PKG%\models\" /E /I /Q >nul
    echo ✓ Models copied
) else (
    echo ⚠ No models found (transcription will be disabled)
    echo   Run download_models.bat to include them
)

REM Create README
echo [3/4] Creating README...
(
echo MeetingRecorder - Portable Edition
echo ===================================
echo.
echo This is a fully standalone version - no installation needed!
echo.
echo USAGE:
echo 1. Double-click MeetingRecorder.exe
echo 2. Grant camera/mic permissions when prompted
echo 3. Configure settings in the Settings tab
echo 4. Done!
echo.
echo FEATURES:
echo - Auto-record meetings when people enter + talk
echo - Smart framing: camera follows speakers
echo - Noise cancellation
echo - Offline transcription ^(Hindi + English^)
echo - Full-text search
echo.
echo FIRST RUN:
echo - Windows Defender will scan the .exe ^(slow first time^)
echo - Some antivirus may show a warning ^(safe to allow^)
echo - App will create a 'data' folder for settings + library
echo.
echo SYSTEM REQUIREMENTS:
echo - Windows 10/11 ^(64-bit^)
echo - 8 GB RAM
echo - Webcam + Microphone
echo.
echo TRANSCRIPTION:
echo If 'models' folder is empty, transcription will be disabled.
echo The app will offer to download models on first run.
echo.
echo RECORDINGS LOCATION:
echo Default: C:\Users\^<YourName^>\Videos\MeetingRecorder\
echo ^(Change in Settings tab^)
echo.
echo 100%% OFFLINE - No internet needed after setup!
) > "%PKG%\README.txt"
echo ✓ README created

REM Zip it
echo [4/4] Creating ZIP archive...
where powershell >nul 2>&1
if errorlevel 1 (
    echo ⚠ PowerShell not found, skipping ZIP
    goto :skip_zip
)

powershell -Command "Compress-Archive -Path '%PKG%' -DestinationPath '%PKG%.zip' -Force" 2>nul
if exist "%PKG%.zip" (
    for %%F in ("%PKG%.zip") do set SIZE=%%~zF
    set /a SIZE_MB=!SIZE! / 1048576
    echo ✓ ZIP created: %PKG%.zip ^(!SIZE_MB! MB^)
) else (
    echo ⚠ ZIP creation failed
)

:skip_zip

echo.
echo ========================================
echo ✓ PORTABLE PACKAGE READY!
echo ========================================
echo.
echo Folder: %PKG%\
if exist "%PKG%.zip" echo ZIP: %PKG%.zip
echo.
echo You can copy this folder to any Windows PC and run!
echo.
pause
