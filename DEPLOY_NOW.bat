@echo off
REM Deploy MeetingRecorder to existing GitHub repo
echo ========================================
echo Deploy to GitHub
echo ========================================
echo.
echo Repository: https://github.com/bslitsupport23/cam_app.git
echo.

REM Check if git is installed
git --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Git not installed!
    echo Download from: https://git-scm.com/download/win
    pause
    exit /b 1
)

echo Checking Git configuration...
git config --global user.email >nul 2>&1
if errorlevel 1 (
    echo.
    echo Setting up Git for first time...
    git config --global user.email "bslitsupport@example.com"
    git config --global user.name "BSL IT Support"
)

echo.
echo [1/5] Initializing repository...
git init

echo [2/5] Adding all files...
git add .

echo [3/5] Creating commit...
git commit -m "MeetingRecorder - Offline webcam auto-recorder

- Auto-detect people + voice activity
- Smart camera framing
- Noise cancellation
- Offline Hindi/English transcription
- Full-text search library
- 100%% offline (no internet needed)
- Single .exe standalone build"

echo [4/5] Setting up remote...
git remote remove origin >nul 2>&1
git remote add origin https://github.com/bslitsupport23/cam_app.git

echo [5/5] Uploading to GitHub...
echo.
echo This may take a few minutes...
echo.

git branch -M main
git push -u origin main --force

if errorlevel 1 (
    echo.
    echo ========================================
    echo ERROR: Push failed!
    echo ========================================
    echo.
    echo Possible issues:
    echo   1. No internet connection
    echo   2. GitHub credentials needed
    echo   3. Repository access denied
    echo.
    echo Solution:
    echo   1. Make sure repo exists and you have access
    echo   2. Try: git push -u origin main
    echo   3. Enter GitHub credentials when prompted
    echo.
    pause
    exit /b 1
)

echo.
echo ========================================
echo ✓✓✓ DEPLOYED TO GITHUB! ✓✓✓
echo ========================================
echo.
echo Code uploaded successfully!
echo.
echo Next steps:
echo.
echo 1. Go to GitHub Actions:
echo    https://github.com/bslitsupport23/cam_app/actions
echo.
echo 2. Wait for "Build Standalone EXE" to complete
echo    (Takes 10-15 minutes first time)
echo.
echo 3. Download MeetingRecorder.exe from artifacts
echo    OR wait for GitHub releases
echo.
echo 4. Run on ANY Windows PC!
echo    No setup. No Python. No dependencies.
echo.
echo Status page:
echo https://github.com/bslitsupport23/cam_app/actions
echo.
pause
