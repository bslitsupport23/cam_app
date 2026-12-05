@echo off
REM Verify app works in offline mode (manual test)
echo ========================================
echo Offline Mode Verification
echo ========================================
echo.
echo This script helps verify the app works with ZERO internet.
echo.
echo MANUAL TEST PROCEDURE:
echo.
echo [Step 1] Build the app
echo    Run: build_standalone.bat
echo    Ensure dist\MeetingRecorder.exe exists
echo.
echo [Step 2] Disconnect network
echo    Option A: Unplug ethernet cable
echo    Option B: Disable WiFi
echo    Option C: Enable Airplane Mode
echo.
echo [Step 3] Run the app
echo    Launch: dist\MeetingRecorder.exe
echo.
echo [Step 4] Test features
echo    [ ] App launches successfully
echo    [ ] Camera preview works
echo    [ ] Audio meter works
echo    [ ] Manual recording works
echo    [ ] Recording saves to disk
echo    [ ] Library shows recordings
echo    [ ] Video playback works
echo    [ ] Settings can be changed
echo.
echo [Step 5] Test transcription ^(if model already downloaded^)
echo    [ ] Enable transcription in settings
echo    [ ] Record a short meeting
echo    [ ] Wait for transcription
echo    [ ] Transcript appears in library
echo    If you see "Model not found" error = GOOD ^(offline mode working^)
echo    If transcription works = GOOD ^(using local model^)
echo    If you see network error = BAD ^(app tried to download^)
echo.
echo [Step 6] Re-enable network
echo    Turn WiFi back on / plug ethernet
echo.
echo ========================================
echo RESULTS:
echo ========================================
echo.
echo ✓ PASS: All features work with network disabled
echo ✗ FAIL: Any feature fails or shows network errors
echo.
echo If PASS: App is truly offline! ✓
echo If FAIL: Check SECURITY.md for troubleshooting
echo.
echo ========================================
echo ADVANCED: Network Monitor Test
echo ========================================
echo.
echo For paranoid verification:
echo.
echo 1. Install Wireshark ^(free^)
echo 2. Start packet capture on your network interface
echo 3. Run MeetingRecorder.exe
echo 4. Use all features for 5 minutes
echo 5. Stop capture and analyze
echo 6. Filter: ip.dst != ^<your_local_IP^>
echo 7. Result should be: ZERO packets from MeetingRecorder.exe
echo.
echo ========================================
echo Windows Firewall Block Test
echo ========================================
echo.
echo Want to block at firewall level?
echo.
set /p BLOCK="Block MeetingRecorder.exe in Windows Firewall? [y/n]: "
if /i "%BLOCK%"=="y" (
    echo.
    echo Creating firewall rule...
    netsh advfirewall firewall add rule name="MeetingRecorder_Block" dir=out program="%CD%\dist\MeetingRecorder.exe" action=block
    if errorlevel 1 (
        echo ERROR: Need administrator privileges
        echo Run this script as Administrator
    ) else (
        echo ✓ Firewall rule created
        echo MeetingRecorder.exe is now blocked from internet access
        echo.
        echo Test the app - it should work normally!
        echo.
        echo To remove the block later:
        echo netsh advfirewall firewall delete rule name="MeetingRecorder_Block"
    )
)
echo.
pause
