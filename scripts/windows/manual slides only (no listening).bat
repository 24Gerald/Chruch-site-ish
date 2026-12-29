@echo off
rem Console and screens without listening: search and show verses by hand.
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
start "" "http://127.0.0.1:%PORT%/console"
set SERVEARGS=--port %PORT%
if not "%CCLI%"=="" set SERVEARGS=%SERVEARGS% --ccli-licence %CCLI%
"%PY%" -m projector serve %SERVEARGS%
pause
