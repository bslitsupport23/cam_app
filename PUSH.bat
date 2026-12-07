@echo off
REM Commit everything and push to GitHub. GitHub Actions then builds the exe.
cd /d "%~dp0"
git add -A
git commit -m "v2.0: encrypted vault, PIN lock, audit log, offline guard, A/V sync fixes"
git push
echo.
echo Pushed. Watch the build here:
echo https://github.com/bslitsupport23/cam_app/actions
echo.
pause
