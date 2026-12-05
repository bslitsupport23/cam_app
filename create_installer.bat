@echo off
REM Create a self-extracting installer (alternative to single .exe)
echo ========================================
echo Installer Creator
echo ========================================
echo.

if not exist "dist\MeetingRecorder.exe" (
    echo ERROR: Build the app first!
    echo Run: build_standalone.bat
    pause
    exit /b 1
)

echo This creates a simple self-extracting installer.
echo.
echo Option 1: Use 7-Zip ^(if installed^)
echo Option 2: Use IExpress ^(built into Windows^)
echo.

set /p CHOICE="Choose option [1/2]: "

if "%CHOICE%"=="1" goto :sevenz
if "%CHOICE%"=="2" goto :iexpress

echo Invalid choice
pause
exit /b 1

:sevenz
echo.
echo Checking for 7-Zip...

where 7z >nul 2>&1
if errorlevel 1 (
    echo ERROR: 7-Zip not found
    echo Install from: https://www.7-zip.org/
    echo Or use Option 2 ^(IExpress^)
    pause
    exit /b 1
)

echo Creating self-extracting archive...
7z a -sfx7z.sfx "MeetingRecorder_Installer.exe" "dist\MeetingRecorder.exe" "dist\README.txt"

if exist "MeetingRecorder_Installer.exe" (
    echo.
    echo ✓ Installer created: MeetingRecorder_Installer.exe
    echo.
    echo Users can run this installer to extract the app.
) else (
    echo ERROR: Failed to create installer
)
pause
exit /b 0

:iexpress
echo.
echo Creating IExpress installer...
echo.

REM Create IExpress directive file
(
echo [Version]
echo Class=IEXPRESS
echo SEDVersion=3
echo [Options]
echo PackagePurpose=InstallApp
echo ShowInstallProgramWindow=0
echo HideExtractAnimation=1
echo UseLongFileName=1
echo InsideCompressed=0
echo CAB_FixedSize=0
echo CAB_ResvCodeSigning=0
echo RebootMode=N
echo InstallPrompt=%%InstallPrompt%%
echo DisplayLicense=%%DisplayLicense%%
echo FinishMessage=%%FinishMessage%%
echo TargetName=%%TargetName%%
echo FriendlyName=%%FriendlyName%%
echo AppLaunched=%%AppLaunched%%
echo PostInstallCmd=%%PostInstallCmd%%
echo AdminQuietInstCmd=%%AdminQuietInstCmd%%
echo UserQuietInstCmd=%%UserQuietInstCmd%%
echo SourceFiles=%%SourceFiles%%
echo [Strings]
echo InstallPrompt=Install MeetingRecorder?
echo DisplayLicense=
echo FinishMessage=MeetingRecorder installed! Run from Start Menu or Desktop.
echo TargetName=MeetingRecorder_Setup.exe
echo FriendlyName=MeetingRecorder
echo AppLaunched=cmd /c copy MeetingRecorder.exe "%%USERPROFILE%%\Desktop\"
echo PostInstallCmd=^<None^>
echo AdminQuietInstCmd=
echo UserQuietInstCmd=
echo SourceFiles0=dist\
echo [SourceFiles]
echo SourceFiles0=dist\
echo [SourceFiles0]
echo %%FILE0%%=MeetingRecorder.exe
echo %%FILE1%%=README.txt
) > iexpress.sed

iexpress /N iexpress.sed

if exist "MeetingRecorder_Setup.exe" (
    echo.
    echo ✓ Installer created: MeetingRecorder_Setup.exe
    echo.
    echo Users can run this to install on their Desktop.
) else (
    echo ERROR: Failed to create installer
)

del iexpress.sed
pause
exit /b 0
