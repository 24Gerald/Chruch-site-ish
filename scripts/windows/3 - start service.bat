@echo off
rem Starts listening, opens the operator console. Close this window to stop.
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
start "" "http://127.0.0.1:%PORT%/console"
rem The projector / LED screen: open http://127.0.0.1:%PORT%/display fullscreen on that screen,
rem or add it to OBS as a Browser Source. To open it automatically in kiosk mode, remove "rem" below:
rem start "" msedge --kiosk "http://127.0.0.1:%PORT%/display" --edge-kiosk-type=fullscreen
"%PY%" -m projector supervise live %ARGS%
pause
