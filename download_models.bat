@echo off
REM Download Whisper model for offline transcription
echo ========================================
echo Whisper Model Downloader
echo ========================================
echo.
echo This will download the Whisper model for offline transcription.
echo Model will be saved in the 'models' folder and bundled into the .exe.
echo.
echo Model options:
echo   base   - 142 MB  (RECOMMENDED - good balance)
echo   tiny   - 75 MB   (faster, less accurate)
echo   small  - 466 MB  (better accuracy)
echo   medium - 1.5 GB  (high accuracy)
echo.

set /p MODEL="Enter model name [base]: " || set MODEL=base
if "%MODEL%"=="" set MODEL=base

echo.
echo Downloading %MODEL% model (may take 5-15 minutes)...
python -c "
from faster_whisper import WhisperModel
from pathlib import Path
import os

models_dir = Path('models')
models_dir.mkdir(exist_ok=True)

try:
    model = WhisperModel('%MODEL%', device='cpu', compute_type='int8', download_root=str(models_dir), local_files_only=False)
    print()
    print('✓ Model downloaded successfully!')
    total = 0
    for root, dirs, files in os.walk(models_dir):
        for f in files:
            size = os.path.getsize(os.path.join(root, f)) / (1024*1024)
            total += size
    print(f'Total size: {total:.0f} MB')
except Exception as e:
    print(f'ERROR: {e}')
    exit(1)
"

if errorlevel 1 (
    echo.
    echo ERROR: Download failed
    pause
    exit /b 1
)

echo.
echo ========================================
echo Next step:
echo   Run: build_standalone.bat
echo ========================================
echo.
pause
