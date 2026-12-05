@echo off
REM Test checklist for validating standalone build
echo ========================================
echo Standalone Build Test Checklist
echo ========================================
echo.
echo Use this checklist to verify the build works on clean systems.
echo.
echo BEFORE TESTING:
echo   [ ] Build completed: dist\MeetingRecorder.exe exists
echo   [ ] File size: 150-350 MB
echo.
echo TEST ENVIRONMENT:
echo   Test on a Windows PC that has:
echo   [ ] NO Python installed
echo   [ ] NO Visual Studio / VC++ redistributables
echo   [ ] NO development tools
echo   [ ] Fresh Windows 10/11 install ^(VM recommended^)
echo.
echo RECOMMENDED: Use Windows Sandbox
echo   1. Enable Windows Sandbox: Settings ^> Apps ^> Optional Features
echo   2. Launch Windows Sandbox
echo   3. Copy MeetingRecorder.exe into Sandbox
echo   4. Run tests below
echo.
echo ----------------------------------------
echo TEST PROCEDURE:
echo ----------------------------------------
echo.
echo 1. LAUNCH TEST
echo    [ ] Copy MeetingRecorder.exe to test PC
echo    [ ] Double-click to launch
echo    [ ] App window appears ^(may take 10-30 sec first time^)
echo    [ ] No error messages about missing DLLs
echo    [ ] No "VCRUNTIME140.dll not found" errors
echo.
echo 2. CAMERA TEST
echo    [ ] Go to Live tab
echo    [ ] Camera preview appears
echo    [ ] Face detection box shows ^(green rectangle^)
echo    [ ] FPS counter shows ~20-30 fps
echo.
echo 3. AUDIO TEST
echo    [ ] Speak near microphone
echo    [ ] Voice meter shows activity ^(percentage increases^)
echo    [ ] No audio errors in status
echo.
echo 4. RECORDING TEST
echo    [ ] Click "Start Recording" button
echo    [ ] State changes to "Recording"
echo    [ ] Duration counter increases
echo    [ ] Click "Stop Recording"
echo    [ ] No errors
echo.
echo 5. LIBRARY TEST
echo    [ ] Go to Library tab
echo    [ ] Previous recording appears in list
echo    [ ] Click the recording
echo    [ ] Details show on right panel
echo    [ ] Thumbnail loads
echo    [ ] Click "Play" button
echo    [ ] Video plays in default player
echo.
echo 6. SETTINGS TEST
echo    [ ] Go to Settings tab
echo    [ ] Change a setting ^(e.g., FPS^)
echo    [ ] Click "Save Settings"
echo    [ ] Close and reopen app
echo    [ ] Setting persisted
echo.
echo 7. AUTO-RECORD TEST ^(optional^)
echo    [ ] Enable Auto-Record in settings
echo    [ ] Walk in front of camera and talk
echo    [ ] Recording starts automatically after 8 seconds
echo    [ ] Walk away / stop talking
echo    [ ] Recording stops after 3 minutes
echo.
echo 8. TRANSCRIPTION TEST ^(optional, requires internet once^)
echo    [ ] Enable Transcription in settings
echo    [ ] Record a short meeting
echo    [ ] Wait for transcription to complete
echo    [ ] Check Library - transcript appears
echo    [ ] Search for a word from the transcript
echo    [ ] Meeting appears in search results
echo.
echo 9. RESTART TEST
echo    [ ] Close app
echo    [ ] Restart Windows
echo    [ ] Launch app again
echo    [ ] All previous recordings still in library
echo    [ ] Settings still saved
echo.
echo 10. UNINSTALL TEST
echo     [ ] Delete MeetingRecorder.exe
echo     [ ] Check C:\Users\^<Name^>\AppData\Local\MeetingRecorder
echo     [ ] Data folder can be deleted manually
echo     [ ] No registry entries ^(app is fully portable^)
echo.
echo ----------------------------------------
echo PASS CRITERIA:
echo ----------------------------------------
echo.
echo ✓ App launches without DLL errors
echo ✓ Camera and audio work
echo ✓ Can record and playback meetings
echo ✓ Settings persist across restarts
echo ✓ No Python installation needed
echo ✓ No VC++ redist errors
echo.
echo If ALL tests pass, the build is ready for distribution!
echo.
echo ----------------------------------------
echo QUICK VM TEST:
echo ----------------------------------------
echo.
echo Fastest way to test:
echo.
echo 1. Open Windows Sandbox
echo 2. Copy MeetingRecorder.exe into it
echo 3. Run the .exe
echo 4. If it works, build is good!
echo.
echo Windows Sandbox is a disposable VM - perfect for testing!
echo.
pause
