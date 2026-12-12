@echo off
rem Opens Office Lite in its own window (Edge app mode). Falls back to the default browser.
set "APP=%~dp0OfficeLite.html"
where msedge >nul 2>nul && (start "" msedge --app="file:///%APP:\=/%" & exit /b)
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" (start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" --app="file:///%APP:\=/%" & exit /b)
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" (start "" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" --app="file:///%APP:\=/%" & exit /b)
start "" "%APP%"
