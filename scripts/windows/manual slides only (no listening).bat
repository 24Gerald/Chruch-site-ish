@echo off
rem Console and screens without listening: search and show verses by hand.
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
start "" "http://127.0.0.1:%PORT%/console"
"%PY%" -m projector serve --port %PORT%
pause
