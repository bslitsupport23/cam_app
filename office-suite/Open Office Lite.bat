@echo off
rem Opens Office Lite in its own fully OFFLINE Edge window.
rem  - separate Edge profile, so your normal Edge (and its sync/extensions) is not used
rem  - every network request is sent to a dead proxy (127.0.0.1:9), so nothing can go online
rem  - background services (sync, updates, telemetry, pings) are switched off
set "APP=%~dp0OfficeLite.html"
set "URL=file:///%APP:\=/%"
set "PROFILE=%LOCALAPPDATA%\OfficeLite\EdgeProfile"
set FLAGS=--user-data-dir="%PROFILE%" --proxy-server="http://127.0.0.1:9" --proxy-bypass-list="<-loopback>" --disable-background-networking --disable-sync --disable-component-update --disable-domain-reliability --disable-features=msEdgeTranslate,AutofillServerCommunication,OptimizationHints,MediaRouter --no-pings --no-first-run --no-default-browser-check --disable-extensions

set "EDGE="
for %%P in ("%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe") do if exist %%P set "EDGE=%%~P"
if defined EDGE (start "" "%EDGE%" %FLAGS% --app="%URL%" & exit /b)

rem Edge not found: open in the default browser (the page itself still blocks all network access)
start "" "%APP%"
