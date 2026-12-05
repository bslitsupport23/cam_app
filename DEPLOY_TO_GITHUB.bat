@echo off
REM Deploy MeetingRecorder code to GitHub
echo ========================================
echo Deploy to GitHub
echo ========================================
echo.
echo This script uploads your code to GitHub
echo and triggers automatic .exe build.
echo.
echo Prerequisites:
echo   [ ] GitHub account created
echo   [ ] Git installed (https://git-scm.com/)
echo   [ ] New empty repository created on GitHub
echo.

set /p GITHUB_URL="Enter your GitHub repository URL: "
if "%GITHUB_URL%"=="" (
    echo ERROR: URL is required
    pause
    exit /b 1
)

echo.
echo Initializing Git repository...
git init
if errorlevel 1 (
    echo ERROR: Git not installed or not in PATH
    echo Download from: https://git-scm.com/download/win
    pause
    exit /b 1
)

echo.
echo Adding all files...
git add .

echo.
echo Creating initial commit...
git commit -m "Initial commit - MeetingRecorder"
if errorlevel 1 (
    echo ERROR: Git config needed
    echo Run:
    echo   git config --global user.email "you@example.com"
    echo   git config --global user.name "Your Name"
    pause
    exit /b 1
)

echo.
echo Setting up main branch...
git branch -M main

echo.
echo Connecting to GitHub...
git remote add origin %GITHUB_URL%

echo.
echo Uploading code to GitHub...
echo This may take a few minutes...
git push -u origin main

if errorlevel 1 (
    echo ERROR: Push failed
    echo Common issues:
    echo   - Wrong repository URL
    echo   - Repository not empty
    echo   - Authentication failed
    pause
    exit /b 1
)

echo.
echo ========================================
echo ✓ Code uploaded to GitHub!
echo ========================================
echo.
echo GitHub Actions will now automatically build!
echo.
echo Next steps:
echo   1. Go to: %GITHUB_URL%/actions
echo   2. Wait for "Build Standalone EXE" to complete (10-15 min)
echo   3. Download MeetingRecorder.exe from artifacts
echo   4. Run on any Windows PC - no setup needed!
echo.
echo View build progress:
echo   %GITHUB_URL%/actions
echo.
pause
