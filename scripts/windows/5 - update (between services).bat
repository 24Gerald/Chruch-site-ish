@echo off
rem Installs the newest version. Only between services: it refuses while the console is open.
rem Your settings, Bibles, songs, logs and recordings are kept. To go back: run with "rollback".
call "%~dp0settings.bat"
cd /d "%ROOT%\engine"
if /i "%~1"=="rollback" (
  "%PY%" -m projector update --rollback --port %PORT%
  pause & exit /b
)
"%PY%" -m projector update --check --port %PORT%
if errorlevel 3 (pause & exit /b 0)
if errorlevel 1 (pause & exit /b 1)
choice /m "Install it now"
if errorlevel 2 exit /b 0
"%PY%" -m projector update --port %PORT%
echo.
echo If anything is wrong after updating, run this file with "rollback" to go back.
pause
