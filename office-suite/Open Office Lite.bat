@echo off
setlocal DisableDelayedExpansion
rem Opens Office Lite in its own fully OFFLINE Edge window.
rem  - separate Edge profile, so your normal Edge (and its sync/extensions) is not used
rem  - every network request is sent to a dead proxy (127.0.0.1:9) and no host name resolves,
rem    so nothing can go online (a company Edge proxy POLICY can override this; the page CSP
rem    still blocks every request - see docs\COMPLIANCE.md)
rem  - background services (sync, updates, telemetry, pings, crash upload) are switched off
set "APP=%~dp0OfficeLite.html"
set "URL=file:///%APP:\=/%"
set "PROFILE=%LOCALAPPDATA%\OfficeLite\EdgeProfile"
set FLAGS=--user-data-dir="%PROFILE%" --proxy-server="http://127.0.0.1:9" --proxy-bypass-list="<-loopback>" --host-resolver-rules="MAP * ~NOTFOUND" --disable-background-networking --disable-sync --disable-component-update --disable-domain-reliability --no-pings --no-first-run --no-default-browser-check --disable-extensions --disable-default-apps --no-service-autorun --metrics-recording-only --disable-crash-reporter --disable-breakpad --disable-client-side-phishing-detection --force-webrtc-ip-handling-policy=disable_non_proxied_udp --disable-features=msEdgeTranslate,AutofillServerCommunication,OptimizationHints,MediaRouter,DialMediaRouteProvider,msSmartScreenProtection,msImplicitSignin,msEdgeShopping,msEdgeSidebarV2,msHubApps,NetworkTimeServiceQuerying,CertificateTransparencyComponentUpdater,InterestFeedContentSuggestions

rem Only Edge under Program Files is trusted (an undefined variable must not turn into a path from the drive root)
set "EDGE="
if defined ProgramFiles(x86) if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not defined EDGE if defined ProgramFiles if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if defined EDGE (start "" "%EDGE%" %FLAGS% --app="%URL%" & exit /b)

rem Edge not found: do NOT fall back to another browser (it could not be locked offline)
echo Microsoft Edge was not found in Program Files. Office Lite runs only in its own locked, offline Edge window.
echo Please ask IT support to install Microsoft Edge.
pause
