@echo off
REM Publish a versioned release: commits, pushes, then tags vX.Y.Z.
REM GitHub Actions builds the exe and attaches it to a GitHub Release.
cd /d "%~dp0"
set VERSION=2.2.0
git add -A
git commit -m "Release v%VERSION%"
git push
git tag -a v%VERSION% -m "Meeting Recorder v%VERSION%"
git push origin v%VERSION%
echo.
echo Release v%VERSION% started. When the build finishes, download it here:
echo https://github.com/bslitsupport23/cam_app/releases/tag/v%VERSION%
echo.
pause
